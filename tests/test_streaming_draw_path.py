from __future__ import annotations

import math
import unittest
from threading import Event

from core.curves.segments import (
    CubicBezierSegment,
    LineSegment,
    MoveSegment,
    PolylineSegment,
    QuadraticBezierSegment,
)
from core.draw_path import (
    _point_to_chord_distance,
    iter_resampled_points,
    iter_stroke_points,
    iter_stroke_screen_points,
)
from core.transform import TransformState


class StreamingDrawPathTests(unittest.TestCase):
    def test_long_polyline_can_be_interrupted_before_reading_the_next_vertex(self):
        class GuardedPoints(tuple):
            def __iter__(self):
                yield self[0]
                yield self[1]
                raise AssertionError("stopped drawing must not expand the rest of the path")

        stop = Event()
        segment = PolylineSegment(GuardedPoints(((0, 0), (90, 0), (90, 90))))
        stream = iter_stroke_screen_points(
            [segment], (0, 0), TransformState(), 0.75, max_step_px=1, abort_event=stop,
        )
        self.assertEqual(next(stream), (0, 0))
        self.assertEqual(next(stream), (1, 0))
        stop.set()
        self.assertIsNone(next(stream, None))

    def test_line_is_resampled_by_arc_length_and_keeps_endpoints(self) -> None:
        points = list(
            iter_stroke_points(
                (MoveSegment((0, 0)), LineSegment((10, 0))),
                (0, 0),
                TransformState(),
                0.75,
                sample_spacing_px=3.0,
            )
        )

        self.assertEqual(points[0], (0.0, 0.0))
        self.assertEqual(points[-1], (10.0, 0.0))
        self.assertLessEqual(max(math.dist(a, b) for a, b in zip(points, points[1:])), 3.000001)

    def test_quadratic_and_cubic_keep_final_endpoint_with_bounded_gaps(self) -> None:
        segments = (
            MoveSegment((0, 0)),
            QuadraticBezierSegment((20, 30), (40, 0)),
            CubicBezierSegment((50, -20), (70, 20), (80, 0)),
        )
        points = list(
            iter_stroke_points(
                segments,
                (100, 200),
                TransformState(),
                0.75,
                sample_spacing_px=3.0,
            )
        )

        self.assertEqual(points[0], (100.0, 200.0))
        self.assertEqual(points[-1], (180.0, 200.0))
        self.assertLessEqual(max(math.dist(a, b) for a, b in zip(points, points[1:])), 3.000001)

    def test_rotation_scale_and_negative_virtual_desktop_coordinates(self) -> None:
        transform = TransformState.with_scale(2.0)
        transform.rotation_deg = 90.0
        points = list(
            iter_stroke_points(
                (MoveSegment((0, 0)), LineSegment((10, 0))),
                (-100, -50),
                transform,
                0.75,
                sample_spacing_px=3.0,
            )
        )

        self.assertAlmostEqual(points[0][0], -100.0)
        self.assertAlmostEqual(points[0][1], -50.0)
        self.assertAlmostEqual(points[-1][0], -100.0)
        self.assertAlmostEqual(points[-1][1], -30.0)

    def test_resampler_removes_duplicates(self) -> None:
        points = list(iter_resampled_points([(0, 0), (0, 0), (2, 0), (2, 0)], 3.0))
        self.assertEqual(points, [(0, 0), (2, 0)])

    def test_resampler_keeps_collinear_turnarounds(self):
        points = list(iter_resampled_points([(0, 0), (5, 0), (1, 0)], 10))
        self.assertIn((5, 0), points)

    def test_resampler_keeps_corner_error_within_one_pixel(self) -> None:
        points = list(iter_resampled_points([(0, 0), (1.5, 1.5), (3, 0)], 3.0))
        error = min(
            _point_to_chord_distance((1.5, 1.5), start, end)
            for start, end in zip(points, points[1:])
        )
        self.assertLessEqual(error, 1.0)


if __name__ == "__main__":
    unittest.main()
