from __future__ import annotations

import queue
import sys
import unittest
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
from unittest.mock import Mock, patch

from core.draw_path import preview_max_half_extent
from core.transform import TransformState
from gui.overlay_bridge import OverlayBridge
from gui.overlay_preview import OverlayPreview
from tests.support import make_preset


class OverlayPreviewColorTests(unittest.TestCase):
    def test_queued_display_is_discarded_when_show_times_out(self):
        bridge = object.__new__(OverlayBridge)
        bridge._ready = Mock()
        bridge._thread = Mock()
        bridge._stopping = Mock()
        bridge._stopping.is_set.return_value = False
        bridge._jobs = queue.SimpleQueue()
        with patch.object(Future, "result", side_effect=FutureTimeoutError), self.assertRaises(FutureTimeoutError):
            bridge.show(make_preset(), TransformState(), (10, 30))
        overlay = Mock()
        bridge._jobs.get_nowait()(overlay)
        overlay.show.assert_not_called()

    def test_visible_preview_redraws_when_color_changes(self) -> None:
        preview = object.__new__(OverlayPreview)
        preview._visible = True
        preview._preset = Mock()
        preview._canvas = Mock()
        preview._last_anchor = (12.0, 34.0)
        preview._redraw = Mock()

        preview.set_color("#55B979")

        self.assertEqual(preview._stroke_color, "#55B979")
        preview._redraw.assert_called_once_with()

    def test_hidden_preview_only_stores_new_color(self) -> None:
        preview = object.__new__(OverlayPreview)
        preview._visible = False
        preview._preset = None
        preview._canvas = None
        preview._last_anchor = (0.0, 0.0)
        preview._redraw = Mock()

        preview.set_color("#E05252")

        self.assertEqual(preview._stroke_color, "#E05252")
        preview._redraw.assert_not_called()

    def test_moving_or_repeating_anchor_never_rebuilds_paths(self):
        preview = OverlayPreview(Mock())
        preview._canvas = Mock()
        preview._window = Mock()
        preview._apply_canvas_size = Mock()
        preview.show(make_preset(), TransformState(), (25, 50))
        preview.update_position((-200, 400))
        preview.update_position((-200, 400))
        self.assertEqual(preview._window.geometry.call_count, 2)
        self.assertEqual(preview._canvas.create_line.call_count, 1)
        preview.set_transform(TransformState(rotation_deg=90))
        self.assertEqual(preview._canvas.create_line.call_count, 2)

    def test_maximum_preview_size_contains_a_rotated_diagonal(self):
        preset = make_preset(points=((-30, -40), (30, 40)))
        self.assertEqual(preview_max_half_extent(preset, 0.75, fit_scale=1.0), 116)

    @unittest.skipUnless(sys.platform == "win32", "needs native Tk transparency")
    def test_native_overlay_uses_negative_coordinates_and_can_be_reused(self):
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        preview = OverlayPreview(root)
        self.addCleanup(preview.destroy)
        preview.show(make_preset(), TransformState(), (-25, 150))
        root.update()
        self.assertEqual(preview._window.winfo_x(), -25 - preview._half_extent)
        self.assertTrue(preview._canvas.find_all())
        preview.hide()
        preview.show(make_preset(points=((0, 0),)), TransformState(), (250, 350))
        root.update()
        self.assertEqual(preview._canvas.type(preview._canvas.find_all()[0]), "oval")


if __name__ == "__main__":
    unittest.main()
