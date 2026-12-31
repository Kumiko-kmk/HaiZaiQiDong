from __future__ import annotations

import threading
import unittest
from unittest.mock import Mock

from core.draw_controller import DrawController, DrawOutcome, DrawSession
from core.mouse_controller import InputInjectionError
from core.stroke_executor import DrawSettings, PathDrawer
from core.transform import TransformState
from tests.support import RecordingMouse, make_preset


class FailingDrawer:
    def __init__(self) -> None:
        self._mouse = RecordingMouse()

    def draw_single_stroke(self, *_args, **_kwargs) -> int:
        raise InputInjectionError("test move", actual=0)


class DrawControllerTests(unittest.TestCase):
    def test_cancel_wakes_worker_and_releases_the_pen_before_finishing(self):
        pressed = threading.Event()
        mouse = RecordingMouse()
        original_press = mouse.press

        def press(button):
            original_press(button)
            pressed.set()

        mouse.press = press
        controller = DrawController(drawer=PathDrawer(mouse))
        session = DrawSession(
            make_preset(points=((0, 0), (10000, 0))), (0, 0), DrawSettings(TransformState())
        )
        results = []
        finished = threading.Event()
        self.assertTrue(controller.start(
            session, on_finish=lambda result: (results.append(result), finished.set())
        ))
        self.assertTrue(pressed.wait(2))
        self.assertFalse(controller.start(session))
        controller.cancel()
        self.assertTrue(finished.wait(2))
        self.assertEqual(results[0].outcome, DrawOutcome.CANCELLED)
        self.assertEqual(mouse.events[-1], ("release_all",))
        self.assertEqual(controller.history.list_entries()[0].status, "已取消")

    def test_history_failure_does_not_leave_ui_waiting(self):
        history = Mock()
        history.add.side_effect = OSError("disk full")
        controller = DrawController(drawer=PathDrawer(RecordingMouse()), history=history)
        done = threading.Event()
        with self.assertLogs("core.draw_controller", level="ERROR"):
            controller.start(
                DrawSession(make_preset(), (0, 0), DrawSettings(TransformState())),
                on_finish=lambda _result: done.set(),
            )
            self.assertTrue(done.wait(2))
        self.assertFalse(controller.is_active)

    def test_input_failure_is_returned_and_recorded(self) -> None:
        preset = make_preset()
        controller = DrawController(drawer=FailingDrawer())
        completed = threading.Event()
        results = []

        with self.assertLogs("core.draw_controller", level="ERROR"):
            self.assertTrue(
                controller.start(
                    DrawSession(preset, (0, 0), DrawSettings(TransformState())),
                    on_finish=lambda result: (results.append(result), completed.set()),
                )
            )
            self.assertTrue(completed.wait(1.0))

        self.assertEqual(results[0].outcome, DrawOutcome.FAILED)
        self.assertEqual(results[0].failure_code, "input_injection_failed")
        self.assertIn("权限", results[0].message)
        history = controller.history.list_entries()
        self.assertEqual(history[0].failure_code, "input_injection_failed")
        self.assertEqual(history[0].draw_button, "right")


if __name__ == "__main__":
    unittest.main()
