"""Planar geometry shared by the edge agent (zone membership, line crossing, floor mapping)
and the backend (zone validation, floor calibration CV-FR-04).

Coordinate conventions
----------------------
* **Image space** – normalized coordinates in ``[0, 1]``: ``x`` to the right, ``y`` downwards,
  relative to the frame width/height. Zones, privacy masks and counting lines are stored this
  way so they survive camera resolution changes.
* **Floor space** – metres on the floor plan: origin at the plan's top-left corner, ``x`` to the
  right, ``y`` downwards (same orientation as the plan image). PRD 2 (digital twin) consumes
  floor coordinates directly.
* **Homography** – a 3x3 matrix mapping image space (normalized) to floor space (metres). It is
  scaled to unit Frobenius norm with the sign chosen so that ``w > 0`` on the calibrated side of
  the horizon; projected points with ``w <= 0`` lie beyond the horizon and are invalid (NaN).
* **Line sides** – "left"/"right" as seen on screen when walking from point A to point B.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import combinations

import numpy as np

Point = tuple[float, float]

_EPS = 1e-9
MAX_POLYGON_POINTS = 64
MIN_POLYGON_AREA = 1e-4  # 0.01 % of the frame
MIN_LINE_LENGTH = 0.02  # 2 % of the frame diagonal-ish


class GeometryError(ValueError):
    """Raised for invalid or degenerate geometry; the message is safe to show to users."""


# --------------------------------------------------------------------------------------------
# Basic primitives
# --------------------------------------------------------------------------------------------


def _orient(a: Sequence[float], b: Sequence[float], c: Sequence[float]) -> float:
    """Twice the signed area of triangle abc (cross product of ab x ac)."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def on_segment(a: Sequence[float], b: Sequence[float], p: Sequence[float], eps: float = 1e-9) -> bool:
    """True if ``p`` lies on the closed segment ``ab`` (within ``eps``)."""
    length = _dist(a, b)
    if length < eps:
        return _dist(a, p) <= eps
    # Distance from p to the infinite line, then bounding-box containment.
    if abs(_orient(a, b, p)) / length > eps:
        return False
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def segments_intersect(
    p1: Sequence[float], p2: Sequence[float], q1: Sequence[float], q2: Sequence[float]
) -> bool:
    """True if closed segments p1p2 and q1q2 intersect (including touching/collinear overlap)."""
    d1 = _orient(q1, q2, p1)
    d2 = _orient(q1, q2, p2)
    d3 = _orient(p1, p2, q1)
    d4 = _orient(p1, p2, q2)
    if ((d1 > _EPS and d2 < -_EPS) or (d1 < -_EPS and d2 > _EPS)) and (
        (d3 > _EPS and d4 < -_EPS) or (d3 < -_EPS and d4 > _EPS)
    ):
        return True
    return (
        (abs(d1) <= _EPS and on_segment(q1, q2, p1))
        or (abs(d2) <= _EPS and on_segment(q1, q2, p2))
        or (abs(d3) <= _EPS and on_segment(p1, p2, q1))
        or (abs(d4) <= _EPS and on_segment(p1, p2, q2))
    )


def segment_intersection_point(
    p1: Sequence[float], p2: Sequence[float], q1: Sequence[float], q2: Sequence[float]
) -> Point | None:
    """Intersection point of two segments, or ``None`` if they do not cross (or are parallel)."""
    r = (p2[0] - p1[0], p2[1] - p1[1])
    s = (q2[0] - q1[0], q2[1] - q1[1])
    denom = r[0] * s[1] - r[1] * s[0]
    if abs(denom) < _EPS:
        return None
    qp = (q1[0] - p1[0], q1[1] - p1[1])
    t = (qp[0] * s[1] - qp[1] * s[0]) / denom
    u = (qp[0] * r[1] - qp[1] * r[0]) / denom
    if -_EPS <= t <= 1 + _EPS and -_EPS <= u <= 1 + _EPS:
        return (p1[0] + t * r[0], p1[1] + t * r[1])
    return None


def line_side(a: Sequence[float], b: Sequence[float], p: Sequence[float], eps: float = 1e-9) -> int:
    """Side of point ``p`` relative to the directed line A->B in image space (y down).

    Returns ``+1`` for the right-hand side as seen on screen when walking from A to B,
    ``-1`` for the left-hand side and ``0`` when ``p`` is (numerically) on the line.
    """
    cross = _orient(a, b, p)
    if cross > eps:
        return 1
    if cross < -eps:
        return -1
    return 0


def side_name_to_sign(side: str) -> int:
    if side == "right":
        return 1
    if side == "left":
        return -1
    raise GeometryError(f"unknown line side {side!r}; expected 'left' or 'right'")


def polygon_area(poly: Sequence[Sequence[float]]) -> float:
    """Unsigned area (shoelace)."""
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = poly[i][0], poly[i][1]
        x2, y2 = poly[(i + 1) % n][0], poly[(i + 1) % n][1]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def polygon_centroid(poly: Sequence[Sequence[float]]) -> Point:
    """Area centroid; falls back to the vertex mean for degenerate polygons."""
    n = len(poly)
    if n == 0:
        raise GeometryError("empty polygon")
    a = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(n):
        x1, y1 = poly[i][0], poly[i][1]
        x2, y2 = poly[(i + 1) % n][0], poly[(i + 1) % n][1]
        f = x1 * y2 - x2 * y1
        a += f
        cx += (x1 + x2) * f
        cy += (y1 + y2) * f
    if abs(a) < _EPS:
        return (sum(p[0] for p in poly) / n, sum(p[1] for p in poly) / n)
    a *= 0.5
    return (cx / (6.0 * a), cy / (6.0 * a))


def point_in_polygon(pt: Sequence[float], poly: Sequence[Sequence[float]]) -> bool:
    """Ray casting point-in-polygon test; points on the boundary count as inside."""
    n = len(poly)
    if n < 3:
        return False
    x, y = pt[0], pt[1]
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i][0], poly[i][1]
        xj, yj = poly[j][0], poly[j][1]
        if on_segment((xi, yi), (xj, yj), (x, y)):
            return True
        if (yi > y) != (yj > y):
            x_int = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_int:
                inside = not inside
        j = i
    return inside


def distance_to_polygon(pt: Sequence[float], poly: Sequence[Sequence[float]]) -> float:
    """Euclidean distance from ``pt`` to the polygon boundary (0 if inside)."""
    if point_in_polygon(pt, poly):
        return 0.0
    best = math.inf
    n = len(poly)
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        best = min(best, distance_point_segment(pt, a, b))
    return best


def distance_point_segment(p: Sequence[float], a: Sequence[float], b: Sequence[float]) -> float:
    ax, ay = a[0], a[1]
    bx, by = b[0], b[1]
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < _EPS * _EPS:
        return _dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / l2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def is_simple_polygon(poly: Sequence[Sequence[float]]) -> bool:
    """True if no two non-adjacent edges intersect and no consecutive vertices coincide."""
    n = len(poly)
    if n < 3:
        return False
    for i in range(n):
        if _dist(poly[i], poly[(i + 1) % n]) < _EPS:
            return False
    if n == 3:
        return abs(_orient(poly[0], poly[1], poly[2])) > _EPS
    edges = [(poly[i], poly[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            # Adjacent edges share a vertex; skip them (including first/last pair).
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            if segments_intersect(edges[i][0], edges[i][1], edges[j][0], edges[j][1]):
                return False
    return True


def bbox_foot_point(xyxy: Sequence[float]) -> Point:
    """Bottom-centre of a box – the point that touches the floor for a standing person."""
    x1, _y1, x2, y2 = xyxy[0], xyxy[1], xyxy[2], xyxy[3]
    return ((x1 + x2) / 2.0, y2)


def bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


# --------------------------------------------------------------------------------------------
# Validation helpers (used by the API and by the edge when loading config)
# --------------------------------------------------------------------------------------------


def _check_points(points: Sequence[Sequence[float]], *, normalized: bool) -> list[Point]:
    out: list[Point] = []
    for idx, p in enumerate(points):
        if len(p) != 2:
            raise GeometryError(f"point {idx} must have exactly two coordinates")
        x, y = float(p[0]), float(p[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            raise GeometryError(f"point {idx} has a non-finite coordinate")
        if normalized and not (-1e-6 <= x <= 1 + 1e-6 and -1e-6 <= y <= 1 + 1e-6):
            raise GeometryError(
                f"point {idx} ({x:.4f}, {y:.4f}) is outside the frame; coordinates must be in [0, 1]"
            )
        if normalized:
            x = min(1.0, max(0.0, x))
            y = min(1.0, max(0.0, y))
        out.append((x, y))
    return out


def validate_polygon(
    points: Sequence[Sequence[float]],
    *,
    normalized: bool = True,
    min_area: float = MIN_POLYGON_AREA,
) -> list[Point]:
    """Validate a zone / privacy-mask polygon and return it as clamped float tuples."""
    if len(points) < 3:
        raise GeometryError("a polygon needs at least 3 points")
    if len(points) > MAX_POLYGON_POINTS:
        raise GeometryError(f"a polygon can have at most {MAX_POLYGON_POINTS} points")
    pts = _check_points(points, normalized=normalized)
    if not is_simple_polygon(pts):
        raise GeometryError("the polygon edges cross each other or repeat a vertex")
    if polygon_area(pts) < min_area:
        raise GeometryError("the polygon is too small")
    return pts


def validate_line(points: Sequence[Sequence[float]], *, normalized: bool = True) -> list[Point]:
    """Validate a counting line (exactly two distinct points)."""
    if len(points) != 2:
        raise GeometryError("a counting line needs exactly 2 points")
    pts = _check_points(points, normalized=normalized)
    if _dist(pts[0], pts[1]) < (MIN_LINE_LENGTH if normalized else _EPS):
        raise GeometryError("the counting line is too short")
    return pts


# --------------------------------------------------------------------------------------------
# Homography (floor calibration, CV-FR-04)
# --------------------------------------------------------------------------------------------


def _normalization_transform(pts: np.ndarray) -> np.ndarray:
    """Hartley normalization: move centroid to origin, scale mean distance to sqrt(2)."""
    centroid = pts.mean(axis=0)
    mean_dist = np.mean(np.linalg.norm(pts - centroid, axis=1))
    if mean_dist < _EPS:
        raise GeometryError("all calibration points are identical")
    s = math.sqrt(2.0) / mean_dist
    return np.array(
        [[s, 0.0, -s * centroid[0]], [0.0, s, -s * centroid[1]], [0.0, 0.0, 1.0]], dtype=float
    )


def _check_general_position(pts: np.ndarray, name: str) -> None:
    uniq = np.unique(np.round(pts, 9), axis=0)
    if len(uniq) < 4:
        raise GeometryError(f"{name}: at least 4 distinct points are required")
    extent = float(np.max(np.ptp(uniq, axis=0)))
    if extent < _EPS:
        raise GeometryError(f"{name}: points are identical")
    centered = uniq - uniq.mean(axis=0)
    sv = np.linalg.svd(centered, compute_uv=False)
    if sv[1] < 1e-6 * max(1.0, float(sv[0])):
        raise GeometryError(f"{name}: points lie on a single line")
    tol = 1e-4 * extent * extent
    if len(uniq) == 4:
        for i, j, k in combinations(range(4), 3):
            if abs(_orient(uniq[i], uniq[j], uniq[k])) < tol:
                raise GeometryError(
                    f"{name}: three of the four points are collinear; spread the points out"
                )


def compute_homography(src: Sequence[Sequence[float]], dst: Sequence[Sequence[float]]) -> np.ndarray:
    """Least-squares homography mapping ``src`` -> ``dst`` (normalized DLT).

    ``src`` are normalized image points, ``dst`` floor points in metres. Needs at least four
    pairs in general position. Raises :class:`GeometryError` for degenerate input.
    """
    if len(src) != len(dst):
        raise GeometryError("the number of image points and floor points must match")
    if len(src) < 4:
        raise GeometryError("at least 4 point pairs are required for floor calibration")
    src_a = np.asarray([[float(p[0]), float(p[1])] for p in src], dtype=float)
    dst_a = np.asarray([[float(p[0]), float(p[1])] for p in dst], dtype=float)
    if not (np.all(np.isfinite(src_a)) and np.all(np.isfinite(dst_a))):
        raise GeometryError("calibration points must be finite numbers")
    _check_general_position(src_a, "image points")
    _check_general_position(dst_a, "floor points")

    ts = _normalization_transform(src_a)
    td = _normalization_transform(dst_a)
    src_n = (ts @ np.c_[src_a, np.ones(len(src_a))].T).T
    dst_n = (td @ np.c_[dst_a, np.ones(len(dst_a))].T).T

    rows = []
    for (x, y, _), (u, v, _) in zip(src_n, dst_n, strict=True):
        rows.append([-x, -y, -1.0, 0.0, 0.0, 0.0, u * x, u * y, u])
        rows.append([0.0, 0.0, 0.0, -x, -y, -1.0, v * x, v * y, v])
    a = np.asarray(rows, dtype=float)
    _, s, vt = np.linalg.svd(a)
    if len(s) >= 8 and s[7] < 1e-12:
        raise GeometryError("calibration points are degenerate; choose points spread over the floor")
    h_n = vt[-1].reshape(3, 3)
    h = np.linalg.inv(td) @ h_n @ ts
    norm = np.linalg.norm(h)
    if not math.isfinite(norm) or norm < _EPS:
        raise GeometryError("calibration failed to produce a valid mapping")
    h = h / norm
    centroid = np.append(src_a.mean(axis=0), 1.0)
    if (h @ centroid)[2] < 0:
        h = -h
    if abs(np.linalg.det(h)) < 1e-15:
        raise GeometryError("calibration produced a singular mapping")
    # All calibration points must lie on the valid side of the horizon.
    w = (h @ np.c_[src_a, np.ones(len(src_a))].T)[2]
    if np.any(w <= _EPS):
        raise GeometryError(
            "calibration points are inconsistent (some map beyond the horizon); check the pairs"
        )
    return h


def apply_homography(h: np.ndarray | Sequence[Sequence[float]], pts: Sequence[Sequence[float]]) -> np.ndarray:
    """Project points with ``h``. Returns an ``(N, 2)`` array; invalid points are NaN."""
    hm = np.asarray(h, dtype=float)
    arr = np.asarray(pts, dtype=float).reshape(-1, 2)
    if arr.size == 0:
        return np.zeros((0, 2), dtype=float)
    homog = np.c_[arr, np.ones(len(arr))] @ hm.T
    w = homog[:, 2]
    out = np.full((len(arr), 2), np.nan, dtype=float)
    valid = w > _EPS
    out[valid] = homog[valid, :2] / w[valid, None]
    return out


def project_point(h: np.ndarray | Sequence[Sequence[float]], pt: Sequence[float]) -> Point | None:
    res = apply_homography(h, [pt])[0]
    if not (math.isfinite(res[0]) and math.isfinite(res[1])):
        return None
    return (float(res[0]), float(res[1]))


def reprojection_errors(
    h: np.ndarray | Sequence[Sequence[float]],
    src: Sequence[Sequence[float]],
    dst: Sequence[Sequence[float]],
) -> np.ndarray:
    """Per-pair distance (in destination units) between projected ``src`` and ``dst``."""
    proj = apply_homography(h, src)
    d = np.asarray(dst, dtype=float).reshape(-1, 2)
    err = np.linalg.norm(proj - d, axis=1)
    err[~np.isfinite(err)] = np.inf
    return err


def homography_rmse(
    h: np.ndarray | Sequence[Sequence[float]],
    src: Sequence[Sequence[float]],
    dst: Sequence[Sequence[float]],
) -> float:
    err = reprojection_errors(h, src, dst)
    if not np.all(np.isfinite(err)):
        return math.inf
    return float(np.sqrt(np.mean(err**2)))


def polygon_to_floor(
    h: np.ndarray | Sequence[Sequence[float]], poly: Sequence[Sequence[float]]
) -> list[Point] | None:
    """Project an image polygon onto the floor; ``None`` if any vertex is beyond the horizon."""
    proj = apply_homography(h, poly)
    if not np.all(np.isfinite(proj)):
        return None
    return [(float(x), float(y)) for x, y in proj]


def homography_to_list(h: np.ndarray) -> list[list[float]]:
    return [[float(v) for v in row] for row in np.asarray(h, dtype=float)]


def validate_homography_matrix(m: Sequence[Sequence[float]]) -> np.ndarray:
    arr = np.asarray(m, dtype=float)
    if arr.shape != (3, 3):
        raise GeometryError("a homography must be a 3x3 matrix")
    if not np.all(np.isfinite(arr)):
        raise GeometryError("the homography contains non-finite values")
    if abs(np.linalg.det(arr)) < 1e-15:
        raise GeometryError("the homography is singular")
    return arr
