"""Run the real Windows UI with temporary data and no input hooks or mouse output.

Use a dedicated process because WebView2 and Tk own native event loops.
"""

import gc
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch


def main() -> None:
    if sys.platform != "win32":
        raise SystemExit("This smoke test requires Windows with WebView2.")
    import webview

    from gui import webview_app

    start = webview.start
    errors = []
    completed = []

    def exercise():
        window = webview_app._WINDOW

        def wait_for(expression):
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if window.evaluate_js(expression):
                    return
                time.sleep(0.1)
            raise AssertionError(f"Timed out waiting for {expression}")

        try:
            if not window.events.loaded.wait(30):
                raise AssertionError("WebView2 did not load the desktop UI")
            wait_for("document.querySelectorAll('.card3d--active').length === 1")
            service = webview_app._SERVICE
            left, top, width, height = service._window_bounds()
            if not service._panel_hit_test(left + width - 1, top + height - 1):
                raise AssertionError("The last physical panel pixel must ignore clicks")
            if service._panel_hit_test(left + width + 1, top + height):
                raise AssertionError("Outside clicks must be eligible for anchoring")
            print("WebView2 loaded cards through the Python bridge", flush=True)
            window.run_js("document.getElementById('btn-preview').click()")
            wait_for("!document.getElementById('btn-stop').disabled && "
                     "!document.getElementById('btn-stop').hidden")
            print("Tk displayed the selected preset", flush=True)
            window.run_js("document.getElementById('btn-stop').click()")
            wait_for("!document.getElementById('btn-preview').hidden")
            window.run_js("document.querySelector('[data-page=canvas]').click()")
            wait_for("document.getElementById('sketch-canvas').offsetWidth > 100")
            window.run_js("canvasEditor.loadPresetStrokes([{points:[[0,0],[1,1]]}]);canvasEditor.clear()")
            wait_for("canvasEditor.hasDraft()")
            deadline = time.monotonic() + 5
            while not webview_app._API._has_draft and time.monotonic() < deadline:
                time.sleep(0.05)
            with patch.object(window, "create_confirmation_dialog", return_value=False) as confirm:
                window.destroy()
                confirm.assert_called_once()
                if not service._running or window.events.closed.is_set():
                    raise AssertionError("Declining native close must keep the desktop running")
            print("Closing with a recoverable draft can be cancelled", flush=True)
            completed.append(True)
        except Exception as error:
            errors.append(error)
        finally:
            with patch.object(window, "create_confirmation_dialog", return_value=True):
                window.destroy()

    router = Mock(position=(360.0, 270.0))
    controller = Mock()
    controller.history.list_entries.return_value = []
    with (
        tempfile.TemporaryDirectory() as temporary,
        patch.dict(os.environ, {"APPDATA": str(Path(temporary).resolve())}),
        patch("gui.app_service.InputRouter", return_value=router),
        patch("gui.app_service.DrawController", return_value=controller),
        patch.object(webview, "start", lambda **kwargs: start(exercise, **kwargs)),
    ):
        webview_app.run_app()

    # Provoke collection of any leaked UI cycles while the process is still alive.
    gc.collect()
    if webview_app._SERVICE.overlay_bridge._thread.is_alive():
        raise AssertionError("The Tk thread did not stop")
    if errors:
        raise errors[0]
    if not completed:
        raise AssertionError("The window closed before the smoke test finished")
    router.enable_ready_mode.assert_called_once()
    router.stop.assert_called_once()
    controller.start.assert_not_called()
    print("Windows UI and Tk preview shut down cleanly")


if __name__ == "__main__":
    main()
