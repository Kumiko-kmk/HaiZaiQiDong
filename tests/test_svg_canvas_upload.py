from __future__ import annotations

import math
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock

from core.curves.flatten import flatten_stroke
from core.curves.segments import CubicBezierSegment, MoveSegment, QuadraticBezierSegment
from gui.app_service import AppService, MAX_SVG_BYTES
from gui.state import AppState
from gui.web_api import WebApi
from presets.registry import MAX_CANVAS_STROKES, PresetRegistry
from presets.svg_import import extract_svg_strokes, svg_to_stroke_dicts
from tests.support import RegistryTestCase, make_app_service


class SvgContourParserTests(unittest.TestCase):
    def test_common_shapes_curves_arcs_and_transforms_are_extracted(self) -> None:
        svg = """<svg xmlns="http://www.w3.org/2000/svg">
          <g transform="translate(4 6) scale(2)">
            <path d="M0 0 C2 0 3 2 5 2 Q7 2 8 4 A2 2 0 0 1 10 6" />
            <line x1="20" y1="0" x2="24" y2="4" />
            <polyline points="30,0 32,2 34,0" />
            <polygon points="40,0 44,0 42,4" />
            <circle cx="52" cy="2" r="2" />
            <ellipse cx="62" cy="2" rx="3" ry="2" />
            <rect x="70" y="0" width="5" height="4" />
          </g>
        </svg>"""

        raw_strokes = extract_svg_strokes(svg)
        strokes = svg_to_stroke_dicts(svg)
        segment_types = {
            segment["type"]
            for stroke in strokes
            for segment in stroke["segments"]
        }

        self.assertGreaterEqual(len(raw_strokes), 7)
        self.assertIn("cubicBezier", segment_types)
        self.assertIn("quadraticBezier", segment_types)
        self.assertIn("polyline", segment_types)
        self.assertTrue(any(stroke.closed for stroke in raw_strokes))
        transformed_start = tuple(raw_strokes[0].segments[0]["to"])
        self.assertEqual(transformed_start, (4.0, 6.0))

    def test_invalid_xml_and_empty_svg_are_rejected(self) -> None:
        with self.assertRaises(ET.ParseError):
            svg_to_stroke_dicts("<svg>")
        with self.assertRaisesRegex(ValueError, "no drawable strokes"):
            svg_to_stroke_dicts("<svg />")

    def test_repository_sample_fits_canvas_stroke_limit(self) -> None:
        sample = Path(__file__).resolve().parents[1] / "presets" / "data" / "lineart_star_scene.svg"
        strokes = svg_to_stroke_dicts(sample.read_text(encoding="utf-8"))

        # The sample has 300 separate paths. None of its gaps are pen strokes.
        self.assertEqual(len(strokes), 300)
        self.assertLessEqual(len(strokes), MAX_CANVAS_STROKES)

    def test_move_always_starts_a_separate_stroke_even_after_closing_or_scaling(self):
        for path in ("M0 0L10 0M100 100L110 100", "M0 0L10 0ZM100 100L110 100",
                     "M0 0L10 0m0 0l10 0", "M0 0L10 0M10.01 0L20 0"):
            for scale in (1, 0.00001, 1000):
                svg = (f'<svg><path stroke="black" fill="none" transform="scale({scale})" '
                       f'd="{path}"/></svg>')
                with self.subTest(path=path, scale=scale):
                    a, b = svg_to_stroke_dicts(svg)
                    self.assertEqual(len(a["segments"]), 3 if "Z" in path else 2)
                    self.assertEqual([s["type"] for s in b["segments"]], ["move", "line"])

    def test_joining_tracing_gaps_requires_opt_in_and_never_bridges_long_distances(self):
        svg = '<svg><path d="M0 0H10 M10.01 0H20 M100 100H110"/></svg>'
        self.assertEqual(len(extract_svg_strokes(svg)), 3)
        self.assertEqual(len(extract_svg_strokes(svg, bridge_gap_factor=1)), 2)

    def test_long_invalid_transform_is_rejected_without_searching_every_suffix(self):
        with self.assertRaisesRegex(ValueError, "变换格式"):
            svg_to_stroke_dicts(f'<svg><line x2="1" transform="{"X" * 100_000}"/></svg>')

    def test_explicit_filled_thick_path_is_reduced_to_its_centerline(self) -> None:
        svg = '<svg><path fill="#000000" d="M0 0 H100 V20 H0 Z" /></svg>'

        strokes = svg_to_stroke_dicts(svg)
        points = [
            point
            for stroke in strokes
            for segment in stroke["segments"]
            for point in segment.get("points", [])
        ]

        self.assertEqual(len(strokes), 1)
        self.assertEqual(len(points), 2)
        self.assertAlmostEqual(points[0][1], points[1][1], places=3)
        self.assertAlmostEqual(points[0][0], -60.0, places=3)
        self.assertAlmostEqual(points[1][0], 60.0, places=3)

    def test_fill_can_produce_both_a_centerline_and_an_isolated_dot(self):
        strokes = svg_to_stroke_dicts(
            '<svg><path fill="black" d="M0 0H100V20H0Z M150 0H170V20H150Z"/></svg>'
        )
        line, dot = [stroke["segments"][0]["points"] for stroke in strokes]
        self.assertEqual(len(line), 2)
        self.assertEqual(dot, [[60, 0]])

    def test_overlapping_filled_shapes_can_reduce_to_one_dot(self):
        svg = ('<svg fill="black"><path d="M0 0H100V100H0Z"/>'
               + '<rect width="100" height="100"/>' * 999 + '</svg>')
        [dot] = svg_to_stroke_dicts(svg)
        self.assertEqual(dot["segments"], [{"type": "polyline", "points": [[0, 0]]}])

    def test_filled_dots_and_two_pixel_components_do_not_disappear_next_to_a_line(self):
        for detail in ('<circle cx="140" cy="10" r="10"/>', '<path d="M190 0h21v20h-21Z"/>'):
            svg = f'<svg fill="black"><path d="M0 0H100V20H0Z"/>{detail}</svg>'
            with self.subTest(detail=detail):
                line, small = svg_to_stroke_dicts(svg)
                self.assertLess(line["segments"][0]["points"][-1][0], 30)
                points = small["segments"][0]["points"]
                self.assertIn(len(points), (1, 2))
                self.assertGreater(min(x for x, _ in points), 55)

    def test_small_svg_units_are_normalized_before_rounding(self):
        [stroke] = svg_to_stroke_dicts('<svg><path d="M0 0 L1e-8 0"/></svg>')
        self.assertEqual([s["to"] for s in stroke["segments"]], [[-60, 0], [60, 0]])

    def test_implicit_fill_basic_shape_keeps_existing_contour_behavior(self) -> None:
        strokes = svg_to_stroke_dicts('<svg><circle cx="10" cy="10" r="8" /></svg>')
        points = strokes[0]["segments"][0]["points"]

        self.assertEqual(len(strokes), 1)
        self.assertGreater(len(points), 20)
        self.assertEqual(points[0], points[-1])


    def test_invalid_or_incomplete_commands_do_not_stall_the_parser(self):
        for data in ("1 2", "M0 0Z 1 2", "M2", "M0 0 L", "M0 0 L 1 2e", "M0 0 X 1 2",
                     "M1 1 A2 2 0 2 0 5 5", "M0 0 L1e888 1"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                svg_to_stroke_dicts(f'<svg><path d="{data}"/></svg>')

    def test_hidden_and_definition_geometry_are_not_drawn(self):
        svg = """<svg>
          <defs><circle r="20"/></defs>
          <clipPath id="a"><rect width="12" height="4"/></clipPath>
          <g style="display: none"><path d="M1 1 L9 10"/></g>
          <line x2="5" visibility="hidden"/>
          <circle opacity="0" r="1"/>
          <line x1="4" y1="2" x2="6" y2="2" transform="rotate(90 4 2)"/>
        </svg>"""
        strokes = extract_svg_strokes(svg)
        self.assertEqual(len(strokes), 1)
        start, end = strokes[0].segments
        for point, expected in [(start["to"], (4, 2)), (end["to"], (4, 4))]:
            self.assertAlmostEqual(point[0], expected[0])
            self.assertAlmostEqual(point[1], expected[1])

    def test_compact_arc_flags_and_implicit_lines(self):
        [stroke] = extract_svg_strokes('<svg><path d="m1 2 3-1a5 5 0 0110 0"/></svg>')
        self.assertEqual(stroke.segments[1]["to"], [4, 1])
        self.assertEqual(stroke.segments[-1]["points"][-1], [14, 1])

    def test_arc_sampling_is_independent_of_source_units(self):
        def drawing(radius, count):
            arc = f'M-{radius} 0 A{radius} {radius} 0 0 1 {radius} 0 A{radius} {radius} 0 0 1 -{radius} 0'
            icons = "".join(
                f'<path transform="translate({3 * radius * (index % 10)} {3 * radius * (index // 10)})" d="{arc}"/>'
                for index in range(count)
            )
            return svg_to_stroke_dicts(f'<svg fill="none" stroke="black">{icons}</svg>')

        [circle] = drawing(.5, 1)
        for arc in circle["segments"][1:]:
            for a, b in zip(arc["points"], arc["points"][1:]):
                midpoint = math.hypot((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                self.assertLess(480 * abs(1 - midpoint / 60), .75)
        self.assertEqual(drawing(.5, 100), drawing(100, 100))

    def test_short_ellipse_arc_keeps_its_tip_and_curvature_after_transform(self):
        tip = 1000 * (1 - math.sqrt(.96))
        for sweep, sign in ((1, 1), (0, -1)):
            for stretch in (1, 100, .01):
                svg = (f'<svg><g transform="scale({stretch} 1)"><path fill="none" stroke="black" '
                       f'd="M0 -20 A{1000 / stretch} 100 0 0 {sweep} 0 20"/></g></svg>')
                with self.subTest(sweep=sweep, stretch=stretch):
                    [stroke] = extract_svg_strokes(svg)
                    points = stroke.segments[-1]["points"]
                    self.assertLessEqual(len(points), 69)
                    self.assertAlmostEqual(max(sign * x for x, _ in points), tip, places=9)
                    for (x1, y1), (x2, y2) in zip(points, points[1:]):
                        y = (y1 + y2) / 2
                        target = 1000 * (math.sqrt(1 - (y / 100) ** 2) - math.sqrt(.96))
                        # At 200% zoom this arc is 960 px high.
                        self.assertLess(abs(sign * (x1 + x2) / 2 - target) * 960 / 40, .75)

    def test_repeated_short_arcs_still_obey_the_global_sample_limit(self):
        pair = "A1000 100 0 0 1 0 20 A1000 100 0 0 0 0 -20"
        with self.assertRaisesRegex(ValueError, "过于复杂"):
            svg_to_stroke_dicts('<svg><path d="M0 -20' + pair * 1000 + '"/></svg>')

    def test_transparent_artboard_and_inherited_guides_do_not_affect_scale(self):
        svg = """<svg>
          <rect width="1000" height="1000" fill="none"/>
          <path fill="none" stroke="rgba(0, 20, 10, 0)" d="M0 0L500 1000"/>
          <path fill="#ffffff00" d="M0 0H100V100Z"/>
          <g style="fill:none;stroke:none">
            <rect width="400" height="200"/>
            <path stroke="black" stroke-opacity="0%" d="M10 10L30 20"/>
            <line stroke="red" stroke-width="0" x2="40"/>
            <path stroke="black" d="M10 10L20 10"/>
          </g>
        </svg>"""
        [stroke] = svg_to_stroke_dicts(svg)
        self.assertEqual([s["to"] for s in stroke["segments"]], [[-60, 0], [60, 0]])

    def test_smooth_commands_only_reflect_same_curve_family(self):
        [stroke] = extract_svg_strokes(
            '<svg><path d="M0 0 Q1 2 3 4 S5 6 7 8 T10 10 t2 3"/></svg>'
        )
        self.assertEqual(stroke.segments[2]["c1"], [3, 4])
        self.assertEqual(stroke.segments[3]["c"], [7, 8])
        self.assertEqual(stroke.segments[4]["c"], [13, 12])
        self.assertEqual(stroke.segments[4]["to"], [12, 13])

    def test_skew_and_nested_transforms_use_svg_order(self):
        [stroke] = extract_svg_strokes(
            '<svg><g transform="translate(2,4) scale(2)">'
            '<path transform="skewX(45)" d="M0 0L2 3"/></g></svg>'
        )
        self.assertAlmostEqual(stroke.segments[-1]["to"][0], 12.0)
        self.assertAlmostEqual(stroke.segments[-1]["to"][1], 10.0)

    def test_short_s_curves_and_collinear_reversals_do_not_collapse(self):
        for segment in (CubicBezierSegment((1, 20), (3, -20), (4, 0)),
                        QuadraticBezierSegment((30, 0), (4, 0))):
            points = flatten_stroke((MoveSegment((0, 0)), segment), 0.5, max_step_px=8.0)
            self.assertGreater(len(points), 2)
            self.assertEqual(points[-1], (4, 0))
            if isinstance(segment, CubicBezierSegment):
                self.assertLess(min(y for x, y in points), -4)
                self.assertGreater(max(y for x, y in points), 4)
            else:
                self.assertGreater(max(x for x, y in points), 15)

    def test_unrenderable_files_are_rejected(self):
        for svg in ('<html><line x2="2"/></html>', '<svg><rect width="NaN" height="2"/></svg>',
                    '<svg><path transform="rotate(1,2)" d="M0 0L1 1"/></svg>',
                    '<svg><polygon points="1 2 3"/></svg>',
                    '<svg>' + '<g>' * 70 + '<line x2="2"/>' + '</g>' * 70 + '</svg>'):
            with self.subTest(svg=svg), self.assertRaises(ValueError):
                svg_to_stroke_dicts(svg)


class SvgCanvasServiceTests(RegistryTestCase):
    split_registry = True

    def _make_service(self, registry: PresetRegistry) -> AppService:
        harness = make_app_service(registry=registry, state=AppState.IDLE)
        harness.service.selected_preset = None
        return harness.service

    def test_svg_is_loaded_as_draft_without_creating_preset_files(self) -> None:
        source = self.root / "fallback-name.svg"
        source.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg"><title>标题名称</title>'
            '<path d="M0 0 L10 10" /></svg>',
            encoding="utf-8",
        )
        service = self._make_service(self.registry)

        result = service.load_svg_to_canvas(source)

        self.assertEqual(result["status"], "loaded")
        self.assertEqual(result["suggestedName"], "标题名称")
        self.assertTrue(result["strokes"])
        self.assertEqual(list(self.custom_dir.rglob("*.json")), [])
        self.assertEqual(list(self.custom_dir.rglob("*.png")), [])
        self.assertEqual(self.registry.list_presets(), [])

    def test_filename_is_used_when_svg_has_no_title(self) -> None:
        source = self.root / "轮廓文件.svg"
        source.write_text('<svg><path d="M0 0 L1 1" /></svg>', encoding="utf-8")
        service = self._make_service(self.registry)

        result = service.load_svg_to_canvas(source)

        self.assertEqual(result["status"], "loaded")
        self.assertEqual(result["suggestedName"], "轮廓文件")

    def test_invalid_empty_oversized_and_overcomplex_svg_return_errors(self) -> None:
        service = self._make_service(self.registry)
        cases = {
            "invalid.svg": "<svg>",
            "empty.svg": "<svg />",
            "complex.svg": "<svg>" + "".join(
                f'<circle cx="{index}" cy="0" r="1" />'
                for index in range(MAX_CANVAS_STROKES + 1)
            ) + "</svg>",
        }
        for filename, content in cases.items():
            path = self.root / filename
            path.write_text(content, encoding="utf-8")
            with self.subTest(filename=filename):
                self.assertEqual(service.load_svg_to_canvas(path)["status"], "error")

        oversized = self.root / "oversized.svg"
        oversized.write_bytes(b" " * (MAX_SVG_BYTES + 1))
        result = service.load_svg_to_canvas(oversized)
        self.assertEqual(result["status"], "error")
        self.assertIn("2 MB", result["message"])


class SvgCanvasWebApiTests(unittest.TestCase):
    def test_cancelled_dialog_returns_explicit_status_without_calling_service(self) -> None:
        service = Mock()
        api = WebApi(service)
        window = Mock()
        window.create_file_dialog.return_value = None
        api.bind_window(window)

        result = api.load_svg_to_canvas()

        self.assertEqual(result["status"], "cancelled")
        service.load_svg_to_canvas.assert_not_called()

    def test_selected_svg_is_delegated_to_service(self) -> None:
        service = Mock()
        service.load_svg_to_canvas.return_value = {"status": "loaded"}
        api = WebApi(service)
        window = Mock()
        window.create_file_dialog.return_value = [r"C:\drawing.svg"]
        api.bind_window(window)

        result = api.load_svg_to_canvas()

        self.assertEqual(result["status"], "loaded")
        service.load_svg_to_canvas.assert_called_once_with(Path(r"C:\drawing.svg"))


if __name__ == "__main__":
    unittest.main()
