from __future__ import annotations

import math
import unittest

from core.draw_path import build_stroke_screen_points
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
