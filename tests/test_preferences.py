from unittest.mock import patch

from core.mouse_controller import MouseButton
from core.preferences import Preferences
from tests.support import RegistryTestCase, make_app_service


class PreferencesTests(RegistryTestCase):
    def test_restart_restores_the_last_saved_settings(self):
        path = self.root / "settings.json"
        first = make_app_service(settings_path=path).service
        first.set_topmost(False)
        first.set_draw_button("left")
        first.set_preview_color("#55b979")
        state = make_app_service(settings_path=path).service.get_state()
        self.assertFalse(state["topmost"])
        self.assertEqual(state["drawButton"], "left")
        self.assertEqual(state["previewColor"], "#55B979")

    def test_bad_values_do_not_override_valid_fields(self):
        path = self.root / "settings.json"
        path.write_text('{"topmost":"no", "drawButton":"left","previewColor":false}')
        self.assertEqual(Preferences.load(path), Preferences(draw_button=MouseButton.LEFT))
        for raw in (b"\xff", b"[" + b"1" * 5000 + b"]", b"[]", b"{"):
            path.write_bytes(raw)
            with self.assertLogs("core.preferences", level="WARNING"):
                self.assertEqual(Preferences.load(path), Preferences())

    def test_write_error_preserves_old_file_and_warns_user(self):
        path = self.root / "settings.json"
        Preferences().save(path)
        service = make_app_service(settings_path=path).service
        with (
            self.assertLogs("gui.app_service", level="WARNING"),
            patch("pathlib.Path.replace", side_effect=PermissionError("read only")),
        ):
            state = service.set_topmost(False)
        self.assertFalse(state["topmost"])
        self.assertIn("本次运行", state["message"])
        self.assertEqual(Preferences.load(path), Preferences())
        self.assertEqual(list(self.root.glob("*.tmp")), [])
