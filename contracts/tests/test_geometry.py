import math

import numpy as np
import pytest

from cctv_contracts.geometry import (
    GeometryError,
    apply_homography,
    bbox_foot_point,
    bbox_iou,
    compute_homography,
    distance_to_polygon,
    homography_rmse,
    is_simple_polygon,
    line_side,
    point_in_polygon,
    polygon_area,
    polygon_centroid,
    polygon_to_floor,
    project_point,
    reprojection_errors,
    segment_intersection_point,
    segments_intersect,
    validate_line,
    validate_polygon,
)

SQUARE = [(0.1, 0.1), (0.5, 0.1), (0.5, 0.5), (0.1, 0.5)]


def test_point_in_polygon_inside_outside_and_boundary():
    assert point_in_polygon((0.3, 0.3), SQUARE)
    assert not point_in_polygon((0.6, 0.3), SQUARE)
    assert point_in_polygon((0.1, 0.3), SQUARE)  # on an edge
    assert point_in_polygon((0.5, 0.5), SQUARE)  # on a vertex
    assert not point_in_polygon((0.3, 0.3), [(0, 0), (1, 1)])  # degenerate


def test_point_in_concave_polygon():
    concave = [(0, 0), (1, 0), (1, 1), (0.5, 0.4), (0, 1)]
    assert point_in_polygon((0.2, 0.5), concave)
    assert not point_in_polygon((0.5, 0.8), concave)


def test_area_and_centroid():
    assert polygon_area(SQUARE) == pytest.approx(0.16)
    cx, cy = polygon_centroid(SQUARE)
    assert (cx, cy) == pytest.approx((0.3, 0.3))
    assert polygon_area([(0, 0), (1, 1)]) == 0.0


def test_simple_polygon_detection():
    assert is_simple_polygon(SQUARE)
    bowtie = [(0, 0), (1, 1), (1, 0), (0, 1)]
    assert not is_simple_polygon(bowtie)
    assert not is_simple_polygon([(0, 0), (0, 0), (1, 1)])
    assert not is_simple_polygon([(0, 0), (0.5, 0.5), (1, 1)])  # collinear triangle


def test_segments_intersect_and_point():
    assert segments_intersect((0, 0), (1, 1), (0, 1), (1, 0))
    assert not segments_intersect((0, 0), (1, 0), (0, 1), (1, 1))
    assert segments_intersect((0, 0), (1, 0), (1, 0), (2, 0))  # touching endpoints
    assert segment_intersection_point((0, 0), (1, 1), (0, 1), (1, 0)) == pytest.approx((0.5, 0.5))
    assert segment_intersection_point((0, 0), (1, 0), (0, 1), (1, 1)) is None


def test_line_side_matches_screen_convention():
    # Walking from A (left) to B (right) on screen, y points down: below the line is the
    # right-hand side.
    a, b = (0.0, 0.5), (1.0, 0.5)
    assert line_side(a, b, (0.5, 0.9)) == 1
    assert line_side(a, b, (0.5, 0.1)) == -1
    assert line_side(a, b, (0.5, 0.5)) == 0


def test_bbox_helpers():
    assert bbox_foot_point([0.2, 0.1, 0.4, 0.9]) == pytest.approx((0.3, 0.9))
    assert bbox_iou([0, 0, 1, 1], [0, 0, 1, 1]) == pytest.approx(1.0)
    assert bbox_iou([0, 0, 1, 1], [2, 2, 3, 3]) == 0.0
    assert bbox_iou([0, 0, 2, 2], [1, 1, 3, 3]) == pytest.approx(1 / 7)


def test_distance_to_polygon():
    assert distance_to_polygon((0.3, 0.3), SQUARE) == 0.0
    assert distance_to_polygon((0.6, 0.3), SQUARE) == pytest.approx(0.1)


def test_validate_polygon_errors():
    with pytest.raises(GeometryError, match="at least 3"):
        validate_polygon([(0, 0), (1, 1)])
    with pytest.raises(GeometryError, match="outside the frame"):
        validate_polygon([(0, 0), (1.5, 0), (1, 1)])
    with pytest.raises(GeometryError, match="cross"):
        validate_polygon([(0, 0), (1, 1), (1, 0), (0, 1)])
    with pytest.raises(GeometryError, match="too small"):
        validate_polygon([(0, 0), (0.001, 0), (0.001, 0.001)])
    with pytest.raises(GeometryError, match="non-finite"):
        validate_polygon([(0, 0), (float("nan"), 0), (1, 1)])
    # Tiny overshoot from UI rounding is clamped, not rejected.
    pts = validate_polygon([(0, 0), (1.0000001, 0), (1, 1)])
    assert pts[1] == (1.0, 0.0)


def test_validate_line():
    assert validate_line([(0.1, 0.5), (0.9, 0.5)]) == [(0.1, 0.5), (0.9, 0.5)]
    with pytest.raises(GeometryError, match="exactly 2"):
        validate_line([(0, 0), (1, 1), (0.5, 0.5)])
    with pytest.raises(GeometryError, match="too short"):
        validate_line([(0.5, 0.5), (0.505, 0.5)])


def _ground_truth_h():
    # A plausible CCTV perspective: image (normalized) -> floor metres.
    return np.array([[8.0, 1.0, 0.5], [0.2, 12.0, 1.0], [0.05, 0.9, 1.0]])


def test_homography_recovers_known_mapping():
    h_true = _ground_truth_h()
    src = [(0.1, 0.4), (0.9, 0.45), (0.85, 0.95), (0.15, 0.9), (0.5, 0.6), (0.3, 0.75)]
    dst = apply_homography(h_true, src)
    h = compute_homography(src, dst.tolist())
    assert homography_rmse(h, src, dst.tolist()) < 1e-6
    test_pt = (0.42, 0.66)
    expected = apply_homography(h_true, [test_pt])[0]
    assert project_point(h, test_pt) == pytest.approx(tuple(expected), abs=1e-6)


def test_homography_four_points_exact():
    src = [(0, 0.5), (1, 0.5), (1, 1), (0, 1)]
    dst = [(0, 0), (10, 0), (10, 5), (0, 5)]
    h = compute_homography(src, dst)
    errs = reprojection_errors(h, src, dst)
    assert np.all(errs < 1e-6)


def test_homography_rejects_degenerate_input():
    with pytest.raises(GeometryError, match="at least 4"):
        compute_homography([(0, 0), (1, 0), (1, 1)], [(0, 0), (1, 0), (1, 1)])
    with pytest.raises(GeometryError, match="must match"):
        compute_homography([(0, 0), (1, 0), (1, 1), (0, 1)], [(0, 0), (1, 0), (1, 1)])
    with pytest.raises(GeometryError, match="single line|collinear"):
        compute_homography(
            [(0, 0), (0.25, 0.25), (0.5, 0.5), (1, 1)], [(0, 0), (1, 0), (1, 1), (0, 1)]
        )
    with pytest.raises(GeometryError, match="collinear"):
        compute_homography([(0, 0), (0.5, 0), (1, 0), (0, 1)], [(0, 0), (1, 0), (1, 1), (0, 1)])
    with pytest.raises(GeometryError, match="distinct"):
        compute_homography([(0, 0), (0, 0), (1, 1), (0, 1)], [(0, 0), (1, 0), (1, 1), (0, 1)])


def test_points_beyond_horizon_are_invalid():
    h = _ground_truth_h()
    # w = 0.05x + 0.9y + 1 is positive for the frame; craft a point with w <= 0.
    bad = (0.0, -2.0)
    assert np.all(np.isnan(apply_homography(h, [bad])))
    assert project_point(h, bad) is None
    assert polygon_to_floor(h, [(0.1, 0.1), bad, (0.5, 0.5)]) is None


def test_floor_polygon_projection():
    src = [(0, 0.5), (1, 0.5), (1, 1), (0, 1)]
    dst = [(0, 0), (10, 0), (10, 5), (0, 5)]
    h = compute_homography(src, dst)
    floor = polygon_to_floor(h, src)
    assert floor is not None
    assert polygon_area(floor) == pytest.approx(50.0, rel=1e-6)
    assert math.isfinite(floor[0][0])
