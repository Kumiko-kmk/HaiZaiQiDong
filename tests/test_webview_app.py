"""Exercise close/renderer events without an OS window or global input hooks."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from webview.event import Event

from gui import webview_app
from gui.web_api import WebApi


class WebViewTests(unittest.TestCase):
    def setUp(self):
        self.service = Mock(topmost=False)
        self.service.start.return_value = {"libraryCount": 20}
        self.window = Mock()
        self.window.events = SimpleNamespace(**{
            name: Event(self.window, True) for name in ("initialized", "loaded", "closing")
        })

    def run_desktop(self, start):
        with (
            patch.object(webview_app, "user_data_root", return_value=Path(".")),
            patch.object(webview_app, "AppService", return_value=self.service),
            patch.object(webview_app.webview, "create_window", return_value=self.window),
            patch.object(webview_app.webview, "start", side_effect=start),
        ):
            webview_app.run_app()

    def test_mshtml_fallback_is_stopped_before_window_and_input_start(self):
        def start(**kwargs):
            self.assertTrue(self.window.events.initialized.set("mshtml"))

        with self.assertRaisesRegex(RuntimeError, "WebView2"):
            self.run_desktop(start)
        self.service.start.assert_not_called()
        self.service.shutdown.assert_called_once()

    def test_declining_native_close_preserves_draft_and_desktop_until_accepted(self):
        def start(**kwargs):
            events = self.window.events
            self.assertFalse(events.initialized.set("edgechromium"))
            events.loaded.set()
            self.service.start.assert_called_once()
            self.window.run_js.assert_called_once()
            api = webview_app._API
            api.set_canvas_draft(True, 42)
            api.set_canvas_draft(False, 41)  # late delivery from a previous save
            self.window.create_confirmation_dialog.side_effect = [False, True]
            self.assertTrue(events.closing.set())
            self.service.shutdown.assert_not_called()
            self.service.cancel_action.assert_called_once()
            self.assertFalse(events.closing.set())
            self.assertEqual(self.window.create_confirmation_dialog.call_count, 2)

        self.run_desktop(start)
        self.service.shutdown.assert_called_once()

    def test_save_then_close_skips_confirmation(self):
        api = WebApi(self.service)
        api.bind_window(self.window)
        api.set_canvas_draft(True, 1)
        api.close_window(False, 2)
        self.window.destroy.assert_called_once()
        self.assertTrue(api._allow_close())
        self.window.create_confirmation_dialog.assert_not_called()
