from __future__ import annotations

import threading
import unittest
from datetime import datetime
from types import SimpleNamespace

from core.draw_controller import DrawOutcome, DrawResult
from core.input_router import InputRouter
from core.mouse_controller import MouseButton
from core.transform import TransformState
from core.preset_fit import MAX_ZOOM, MIN_ZOOM
from gui.app_service import AppService
from gui.state import AppState
from tests.support import make_app_service, make_preset
from unittest.mock import patch


class AppServiceTerminationTests(unittest.TestCase):
    def _make_service(self, *, start_result: bool = True):
        harness = make_app_service(start_result=start_result)
        return harness.service, harness.router, harness.controller

    def test_physical_cancel_waits_for_draw_finish_before_idle(self) -> None:
        service, router, controller = self._make_service()
        observed_states = []
        service.set_ui_notifier(lambda state: observed_states.append(state["appState"]))

        service._start_draw((10.0, 20.0))
        cancel_callback = router.enable_drawing_mode.call_args.kwargs["on_cancel"]
        finish_callback = controller.start.call_args.kwargs["on_finish"]

        cancel_callback()
        cancel_callback()

        self.assertEqual(service.app_state, AppState.TERMINATING)
        controller.cancel.assert_called_once_with()
        self.assertEqual(observed_states, ["drawing", "terminating"])

        finish_callback(DrawResult(DrawOutcome.CANCELLED, 0.1, message="绘制已取消。"))

        self.assertEqual(service.app_state, AppState.IDLE)
        router.disable_drawing_mode.assert_called_once_with()
        self.assertEqual(observed_states, ["drawing", "terminating", "idle"])

    def test_normal_finish_returns_directly_to_idle(self) -> None:
        service, router, controller = self._make_service()
        observed_states = []
        service.set_ui_notifier(lambda state: observed_states.append(state["appState"]))

        service._start_draw((10.0, 20.0))
        finish_callback = controller.start.call_args.kwargs["on_finish"]
        finish_callback(DrawResult(DrawOutcome.SUCCESS, 0.1, message="绘制完成。"))

        self.assertEqual(service.app_state, AppState.IDLE)
        controller.cancel.assert_not_called()
        self.assertEqual(observed_states, ["drawing", "idle"])

    def test_failure_returns_to_idle_and_notifies_message(self) -> None:
        service, _router, controller = self._make_service()
        states = []
        service.set_ui_notifier(lambda state: states.append(state))

        service._start_draw((10.0, 20.0))
        finish_callback = controller.start.call_args.kwargs["on_finish"]
        finish_callback(
            DrawResult(
                DrawOutcome.FAILED,
                0.1,
                failure_code="input_injection_failed",
                message="鼠标输入注入失败。",
            )
        )

        self.assertEqual(service.app_state, AppState.IDLE)
        self.assertEqual(states[-1]["message"], "鼠标输入注入失败。")

    def test_start_failure_rolls_back_to_idle(self) -> None:
        service, router, _controller = self._make_service(start_result=False)

        service._start_draw((10.0, 20.0))

        self.assertEqual(service.app_state, AppState.IDLE)
        router.disable_drawing_mode.assert_called_once_with()

    def test_terminating_state_disables_cards(self) -> None:
        service, _router, _controller = self._make_service()
        service.app_state = AppState.TERMINATING

        state = service.get_state()

        self.assertEqual(state["appState"], "terminating")
        self.assertFalse(state["cardsEnabled"])

    def test_unavailable_bounds_and_physical_virtual_screen_coordinates(self) -> None:
        service, _, _ = self._make_service()
        service.set_window_bounds_provider(lambda: None)
        self.assertTrue(service._panel_hit_test(1200, 420))
        service.set_window_bounds_provider(lambda: (-900, 150, 720, 446))
        self.assertTrue(service._panel_hit_test(-900, 150))
        self.assertTrue(service._panel_hit_test(-181, 595))
        self.assertFalse(service._panel_hit_test(-180, 595))
        self.assertFalse(service._panel_hit_test(-181, 596))

    def test_draw_button_setting_controls_next_draw_session(self) -> None:
        service, _router, _controller = self._make_service()
        service._build_settings = AppService._build_settings.__get__(service, AppService)

        state = service.set_draw_button("left")
        settings = service._build_settings()

        self.assertEqual(state["drawButton"], "left")
        self.assertEqual(settings.button, MouseButton.LEFT)

    def test_invalid_draw_button_is_rejected(self) -> None:
        service, _router, _controller = self._make_service()

        state = service.set_draw_button("middle")

        self.assertEqual(state["drawButton"], "right")
        self.assertEqual(state["message"], "无效的绘制方式。")

    def test_preview_color_is_validated_and_forwarded(self) -> None:
        service, _router, _controller = self._make_service()

        state = service.set_preview_color("#55b979")

        service.overlay_bridge.set_color.assert_called_once_with("#55B979")
        self.assertIsNone(state["message"])

        invalid = service.set_preview_color("red")
        self.assertEqual(invalid["message"], "无效的预览颜色。")
        self.assertEqual(service.overlay_bridge.set_color.call_count, 1)

    def test_ready_cancel_hides_preview_and_resets_transform(self) -> None:
        service, router, _controller = self._make_service()
        observed_states = []
        service.set_ui_notifier(lambda state: observed_states.append(state["appState"]))

        service._cancel_ready()

        self.assertEqual(service.app_state, AppState.IDLE)
        router.disable_ready_mode.assert_called_once_with()
        service.overlay_bridge.hide.assert_called_once_with()
        service._reset_transform.assert_called_once_with()
        self.assertEqual(observed_states, ["idle"])

    def test_ready_mode_wires_cancel_callback_and_clamps_keyboard_scaling(self) -> None:
        service, router, _controller = self._make_service()
        service.transform = TransformState(zoom=MAX_ZOOM)

        service._enter_ready()
        callbacks = router.enable_ready_mode.call_args.kwargs
        callbacks["on_scale"](1.1)

        self.assertEqual(service.transform.zoom, MAX_ZOOM)
        self.assertNotIn("on_flip", callbacks)

        service.transform.zoom = MIN_ZOOM
        callbacks["on_scale"](1.0 / 1.1)
        self.assertEqual(service.transform.zoom, MIN_ZOOM)
        callbacks["on_cancel"]()
        self.assertEqual(service.app_state, AppState.IDLE)

    def test_escape_claimed_while_anchor_holds_lock_prevents_draw(self):
        router = InputRouter()
        ctx = make_app_service(router=router, state=AppState.IDLE)
        service = ctx.service
        service.confirm_card()
        captured = threading.Event()
        cancel = router._on_cancel

        def pending_cancel():
            captured.set()
            cancel()

        router._on_cancel = pending_cancel
        with service._state_lock:
            esc = SimpleNamespace(flags=0, vkCode=27)
            thread = threading.Thread(target=router._handle_win32_keyboard_event, args=(0x100, esc))
            thread.start()
            self.assertTrue(captured.wait(2))
            service._on_anchor((100, 100))
        thread.join(2)
        self.assertFalse(thread.is_alive())
        ctx.controller.start.assert_not_called()
        self.assertEqual(service.app_state, AppState.IDLE)

    def test_old_input_callbacks_cannot_affect_another_preview(self):
        service, router, controller = self._make_service()
        service._enter_ready()
        callbacks = router.enable_ready_mode.call_args.kwargs
        service.cancel_action()
        service.confirm_card()
        callbacks["on_cancel"]()
        callbacks["on_anchor"]((300, 400))
        self.assertEqual(service.app_state, AppState.READY)
        controller.start.assert_not_called()

    @patch("core.input_router._cursor_position", side_effect=[(-300, 20), (615, 330), None])
    def test_keyboard_preview_refreshes_position_even_without_a_move_event(self, _cursor):
        router = InputRouter()
        ctx = make_app_service(router=router, state=AppState.IDLE)
        for actual in ((-300, 20), (615, 330), (615, 330)):
            ctx.service.confirm_card()
            self.assertEqual(ctx.overlay.show.call_args.args[-1], actual)
            self.assertEqual(router.position, actual)
            ctx.service.cancel_action()

    @patch("core.preset_fit.get_screen_size", return_value=(1920, 1080))
    def test_confirm_uses_visible_card_and_cancel_is_idempotent(self, _screen):
        service, router, _controller = self._make_service()
        service.app_state = AppState.IDLE
        service.filtered_presets = [service.selected_preset, make_preset(preset_id="next")]
        self.assertEqual(service.confirm_card("next")["selectedPresetId"], "next")
        self.assertEqual(service.confirm_card("next")["appState"], "ready")
        self.assertEqual(service.cancel_action()["appState"], "idle")
        self.assertEqual(service.cancel_action()["appState"], "idle")
        router.disable_ready_mode.assert_called_once()

    def test_unavailable_preview_never_arms_global_clicks(self):
        service, router, _controller = self._make_service()
        service.app_state = AppState.IDLE
        service.overlay_bridge.show.side_effect = RuntimeError("missing Tcl")
        with self.assertLogs("gui.app_service", level="ERROR"):
            response = service.confirm_card()
        self.assertEqual(response["appState"], "idle")
        self.assertIn("无法显示预览", response["message"])
        router.enable_ready_mode.assert_not_called()

    def test_progress_and_rotation_updates_skip_library_and_history(self):
        service, _router, controller = self._make_service()
        states = []
        service.set_ui_notifier(states.append)
        service._on_rotation(-5)
        self.assertEqual(states[-1]["transform"]["rotationDeg"], 355)
        service._start_draw((50, 80))
        controller.start.call_args.kwargs["on_progress"](1, 1)
        self.assertEqual(states[-1]["strokeIndex"], 1)
        self.assertTrue(all("presets" not in s and "history" not in s for s in states))
        service.set_ui_notifier(lambda _state: controller.cancel.assert_called_once())
        service.cancel_action()
        controller.cancel.assert_called_once()

    def test_start_exception_restores_idle_and_reports_an_error(self):
        service, router, controller = self._make_service()
        controller.start.side_effect = RuntimeError("start failed")
        states = []
        service.set_ui_notifier(states.append)
        with self.assertLogs("gui.app_service", level="ERROR"):
            service._start_draw((50, 80))
        self.assertEqual(service.app_state, AppState.IDLE)
        self.assertIn("无法开始", states[-1]["message"])
        router.disable_drawing_mode.assert_called_once()

    def test_ready_anchor_hides_preview_and_starts_drawing(self) -> None:
        service, router, controller = self._make_service()

        service._enter_ready()
        anchor_callback = router.enable_ready_mode.call_args.kwargs["on_anchor"]
        anchor_callback((320.0, 240.0))

        self.assertEqual(service.app_state, AppState.DRAWING)
        service.overlay_bridge.hide.assert_called_once_with()
        controller.start.assert_called_once()
        session = controller.start.call_args.args[0]
        self.assertEqual(session.anchor, (320.0, 240.0))

    def test_history_state_includes_button_and_event_details(self) -> None:
        service, _router, controller = self._make_service()
        controller.history.list_entries.return_value = [
            SimpleNamespace(
                timestamp=datetime(2026, 7, 14, 10, 30, 15),
                preset_name="Test",
                anchor=(320.0, 240.0),
                scale=1.25,
                rotation_deg=15.0,
                flip_label="水平",
                draw_button="left",
                status="完成",
                duration_sec=2.4,
                failure_code=None,
                message="绘制完成。",
                event_count=128,
            )
        ]

        entry = service.get_state()["history"][0]

        self.assertNotIn("anchor", entry)
        self.assertNotIn("rotation", entry)
        self.assertNotIn("flip", entry)
        self.assertEqual(entry["drawButton"], "left")
        self.assertEqual(entry["eventCount"], 128)
        self.assertEqual(entry["time"], "07-14 10:30")
        self.assertEqual(entry["timestamp"], "2026-07-14T10:30:15")


if __name__ == "__main__":
    unittest.main()
