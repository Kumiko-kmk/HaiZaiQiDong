"""Compare the row-based implementation to the original Zhang-Suen rules."""

import unittest
from itertools import product

from presets.svg_centerline import _rasterize_shapes, _removable_pixels, _trace_skeleton, _untraced_dots


class CenterlineTests(unittest.TestCase):
    def test_isolated_short_edges_and_untraced_components_are_preserved(self):
        self.assertEqual(_trace_skeleton({(0, 0), (1, 0)}), [[(0.5, 0.5), (1.5, 0.5)]])
        rows = [0b1100011, 0b1100011, 0, 0b0110000]
        self.assertEqual(_untraced_dots(rows, [[(.5, .5)]]), [[(6, 1)], [(5, 3.5)]])

    def test_all_eight_neighbor_patterns_in_both_phases(self):
        for neighbors in product((0, 1), repeat=8):
            n, ne, e, se, s, sw, w, nw = neighbors
            turns = sum(a == 0 and b == 1 for a, b in zip(neighbors, neighbors[1:] + neighbors[:1]))
            for phase in (0, 1):
                excluded = ((n * e * s or e * s * w) if phase == 0 else
                            (n * e * w or n * s * w))
                expected = 2 <= sum(neighbors) <= 6 and turns == 1 and not excluded
                actual = _removable_pixels(nw + 2*n + 4*ne, w + 2 + 4*e, sw + 2*s + 4*se, phase)
                self.assertEqual(bool(actual & 2), expected, (phase, neighbors))

    def test_evenodd_and_nonzero_preserve_different_winding_rules(self):
        outer = [(0, 0), (5, 0), (5, 5), (0, 5)]
        inner = [(1, 1), (4, 1), (4, 4), (1, 4)]
        ring = [0b11111, 0b10001, 0b10001, 0b10001, 0b11111]
        self.assertEqual(_rasterize_shapes([([outer, inner], "evenodd")], 5, 5), ring)
        self.assertEqual(_rasterize_shapes([([outer, inner[::-1]], "nonzero")], 5, 5), ring)
        self.assertEqual(_rasterize_shapes([([outer, inner], "nonzero")], 5, 5), [31] * 5)

    def test_excessive_scanline_crossings_stop_early(self):
        zigzag = [(i / 10, 550 * (i % 2)) for i in range(4000)]
        with self.assertRaisesRegex(ValueError, "交叉过多"):
            _rasterize_shapes([([zigzag], "nonzero")], 560, 560)
