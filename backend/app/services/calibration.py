"""Floor calibration (CV-FR-04): homography from >= 4 clicked point pairs, with quality warnings."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from cctv_contracts.geometry import (
    GeometryError,
    compute_homography,
    homography_rmse,
    homography_to_list,
    polygon_area,
    reprojection_errors,
)

from app.errors import InvalidCalibration

RMSE_WARN_M = 0.5
POINT_WARN_M = 1.0
MIN_COVERAGE = 0.20


def convex_hull(points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
    pts = sorted({(float(p[0]), float(p[1])) for p in points})
    if len(pts) <= 2:
        return pts

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def compute_calibration(
    *,
    floor_id: Any,
    floor_width_m: float,
    floor_height_m: float,
    image_points: Sequence[Sequence[float]],
    floor_points: Sequence[Sequence[float]],
    calibrated_at: datetime | None,
    calibrated_by: str | None,
    locale: str = "en",
) -> dict[str, Any]:
    if len(image_points) != len(floor_points):
        raise InvalidCalibration("the number of image points and floor points must match")
    if len(image_points) < 4:
        raise InvalidCalibration("at least 4 point pairs are required for floor calibration")
    img = [(float(p[0]), float(p[1])) for p in image_points]
    flr = [(float(p[0]), float(p[1])) for p in floor_points]
    for i, (x, y) in enumerate(img):
        if not (math.isfinite(x) and math.isfinite(y)) or not (-1e-6 <= x <= 1 + 1e-6 and -1e-6 <= y <= 1 + 1e-6):
            raise InvalidCalibration(f"image point {i} must be inside the frame (normalized 0..1)")
    for i, (x, y) in enumerate(flr):
        if not (math.isfinite(x) and math.isfinite(y)):
            raise InvalidCalibration(f"floor point {i} must be a finite number")
    try:
        h = compute_homography(img, flr)
    except GeometryError as exc:
        raise InvalidCalibration(str(exc)) from exc
    errors = [float(e) for e in reprojection_errors(h, img, flr)]
    rmse = float(homography_rmse(h, img, flr))
    if not math.isfinite(rmse):
        raise InvalidCalibration("calibration points are inconsistent; check the point pairs")
    id_ = locale.startswith("id")
    warnings: list[str] = []
    if rmse > RMSE_WARN_M:
        warnings.append(
            f"Galat rata-rata {rmse:.2f} m melebihi 0,5 m; periksa pasangan titik." if id_ else f"Average error {rmse:.2f} m exceeds 0.5 m; check the point pairs."
        )
    bad = [i for i, e in enumerate(errors) if e > POINT_WARN_M]
    if bad:
        idx = ", ".join(str(i + 1) for i in bad)
        warnings.append(f"Titik {idx} meleset lebih dari 1 m." if id_ else f"Point(s) {idx} are off by more than 1 m.")
    if len(img) < 5:
        warnings.append("Tambahkan titik ke-5 untuk verifikasi." if id_ else "Add a 5th point to verify the calibration.")
    coverage = polygon_area(convex_hull(img)) if len(img) >= 3 else 0.0
    if coverage < MIN_COVERAGE:
        warnings.append(
            f"Titik hanya mencakup {coverage * 100:.0f}% bingkai; sebarkan titik lebih luas."
            if id_
            else f"The points cover only {coverage * 100:.0f}% of the frame; spread them out."
        )
    margin = 0.5
    if any(x < -margin or y < -margin or x > floor_width_m + margin or y > floor_height_m + margin for x, y in flr):
        warnings.append("Beberapa titik lantai berada di luar denah." if id_ else "Some floor points lie outside the floor plan.")
    return {
        "floor_id": floor_id,
        "image_points": [list(p) for p in img],
        "floor_points": [list(p) for p in flr],
        "homography": homography_to_list(h),
        "rmse_m": round(rmse, 4),
        "point_errors_m": [round(e, 4) for e in errors],
        "warnings": warnings,
        "calibrated_at": calibrated_at,
        "calibrated_by": calibrated_by,
    }


def calibration_json(calib: dict[str, Any]) -> dict[str, Any]:
    out = dict(calib)
    out["floor_id"] = str(calib["floor_id"])
    if isinstance(out.get("calibrated_at"), datetime):
        out["calibrated_at"] = out["calibrated_at"].isoformat()
    return out
