from __future__ import annotations

import math
import unittest

from core.draw_path import (
    build_stroke_screen_points, iter_stroke_screen_points, max_screen_gap, preview_max_half_extent,
)
from core.preset_fit import fit_scale_for_preset, preset_model_half_extents
from core.transform import TransformState
from presets.models import Preset


def rectangle_preset(preset_id: str, width: float, height: float) -> Preset:
    half_w = width / 2.0
    half_h = height / 2.0
    return Preset.from_dict(
        {
            "id": preset_id,
            "name": preset_id,
            "version": 3,
            "strokes": [
                {
                    "segments": [
                        {
                            "type": "polyline",
                            "points": [
                                [-half_w, -half_h],
                                [half_w, -half_h],
                                [half_w, half_h],
                                [-half_w, half_h],
                            ],
                        }
                    ]
                }
            ],
        }
    )


class PresetFitTests(unittest.TestCase):
    def test_tiny_polyline_steps_are_preserved_at_screen_scale(self):
        for size in (1e-8, 1e-4, 10, 1e5):
            points = [[i * size / 40, 0] for i in range(-40, 41)]
            preset = Preset.from_dict({"id": "fine", "strokes": [{"points": points}]})
            transform = TransformState.with_scale(fit_scale_for_preset(preset, 1920, 1080))
            args = (preset.strokes[0].segments, (0, 0), transform, .75)
            preview = build_stroke_screen_points(*args, max_step_px=math.inf)
            actual = list(iter_stroke_screen_points(*args))
            self.assertEqual(len(preview), len(points))
            self.assertEqual((preview[0], preview[-1]), (actual[0], actual[-1]))
            self.assertAlmostEqual(preview[-1][0] - preview[0][0], 480)

    def test_preview_and_draw_keep_disjoint_arc_starts_and_thin_ellipse_turns(self):
        for angles, move in [((0, 90), True), ((-20, 70), False), ((340, 70), True)]:
            for curve in [dict(type="ellipse", rx=100, ry=0.1), dict(type="arc", radius=100)]:
                with self.subTest(angles=angles, move=move, curve=curve):
                    parts = [{"type": "move", "to": [0, 0]}] if move else []
                    parts.append(dict(curve, center=[0, 0], startAngle=angles[0], endAngle=angles[1]))
                    preset = Preset.from_dict({"id": "tip", "strokes": [{"segments": parts}]})
                    scale = fit_scale_for_preset(preset, 1920, 1080)
                    args = (preset.strokes[0].segments, (0, 0), TransformState.with_scale(scale), 0.75)
                    preview = build_stroke_screen_points(*args, max_step_px=math.inf)
                    actual = list(iter_stroke_screen_points(*args))
                    self.assertAlmostEqual(max(x for x, _ in preview), 100 * scale)
                    self.assertAlmostEqual(max(x for x, _ in actual), 100 * scale)
                    self.assertLessEqual(max_screen_gap(actual), 8.000001)
                    self.assertGreaterEqual(preview_max_half_extent(preset, .75, fit_scale=scale), 200 * scale)

    def test_small_repeated_arcs_cannot_expand_into_an_unbounded_preview(self):
        for size in (0.00001, 1):
            segment = {"type": "arc", "center": [0, 0], "radius": size}
            with self.assertRaisesRegex(ValueError, "采样点过多"):
                Preset.from_dict({"id": "repeat", "strokes": [{"segments": [segment] * 7000}]})

    def test_small_bezier_loops_are_not_mistaken_for_a_single_dot(self):
        for size in (0.001, 0.1, 1, 10000):
            for segment, amplitude in (
                ({"type": "quadraticBezier", "c": [size, 0]}, size / 2),
                ({"type": "cubicBezier", "c1": [size, 0], "c2": [-size, 0]}, size / math.sqrt(12)),
            ):
                preset = Preset.from_dict({"id": "loop", "strokes": [{"segments": [
                    {"type": "move", "to": [0, 0]}, dict(segment, to=[0, 0]),
                ]}]})
                scale = fit_scale_for_preset(preset, 1920, 1080)
                self.assertAlmostEqual(scale * amplitude, 240)
        self.assertEqual(fit_scale_for_preset(rectangle_preset("dot", 0, 0), 1920, 1080), 1)

    def test_ellipse_extrema_include_rotated_axes_and_thin_curves(self):
        for angle in (0, 30, 90, 180):
            preset = Preset.from_dict({"id": "oval", "strokes": [{"segments": [
                {"type": "ellipse", "center": [0, 0], "rx": 0.01, "ry": 90, "rotation": angle},
            ]}]})
            x, y = preset_model_half_extents(preset)
            c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            self.assertAlmostEqual(x, math.hypot(0.01 * c, 90 * s))
            self.assertAlmostEqual(y, math.hypot(0.01 * s, 90 * c))
            points = build_stroke_screen_points(
                preset.strokes[0].segments, (0, 0), TransformState(), 0.75,
            )
            self.assertAlmostEqual(max(math.hypot(*point) for point in points), 90)

    def test_partial_arc_includes_only_extrema_inside_its_sweep(self):
        preset = Preset.from_dict({"id": "arc", "strokes": [{"segments": [
            {"type": "arc", "center": [2, 0], "radius": 5, "startAngle": 330, "endAngle": 30},
        ]}]})
        x, y = preset_model_half_extents(preset)
        self.assertAlmostEqual(x, 7)
        self.assertAlmostEqual(y, 2.5)

    def test_landscape_preset_uses_landscape_target(self) -> None:
        preset = rectangle_preset("landscape", 400, 200)

        self.assertAlmostEqual(fit_scale_for_preset(preset, 1920, 1080), 1.2)

    def test_portrait_preset_uses_portrait_target(self) -> None:
        preset = rectangle_preset("portrait", 200, 400)

        self.assertAlmostEqual(fit_scale_for_preset(preset, 1920, 1080), 1.2)


if __name__ == "__main__":
    unittest.main()
