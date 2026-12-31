"""Own Tk on a dedicated thread, away from the WebView and input callbacks."""

from __future__ import annotations

import logging
import queue
import threading
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
from dataclasses import replace
from typing import Callable

from gui.tk_env import ensure_tcl_tk_env

ensure_tcl_tk_env()

import tkinter as tk

from core.curves.flatten import PreviewTooComplex
from core.transform import TransformState
from gui.overlay_preview import OverlayPreview, Point
from presets.models import Preset

_LOG = logging.getLogger(__name__)


class OverlayBridge:
    def __init__(self) -> None:
        self._ready = threading.Event()
        self._jobs: queue.SimpleQueue[Callable[[OverlayPreview], None]] = queue.SimpleQueue()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._tk_loop, daemon=True, name="preview")
        self._thread.start()

    def _tk_loop(self) -> None:
        try:
            root = tk.Tk()
            root.withdraw()
            overlay = OverlayPreview(root)
        except Exception:
            _LOG.exception("Unable to initialize preview")
            self._ready.set()
            return
        self._ready.set()

        # A recursive local pump closes over itself, root and overlay. That
        # cycle can outlive the thread and leave Python to finalize the Tcl
        # interpreter on a WebView thread (Tcl_AsyncDelete aborts the process).
        try:
            root.after(0, self._pump, root, overlay)
            root.mainloop()
        finally:
            try:
                overlay.destroy()
            finally:
                root.destroy()

    def _pump(self, root: tk.Tk, overlay: OverlayPreview) -> None:
        if self._stopping.is_set():
            root.quit()
            return
        for _ in range(32):
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                break
            try:
                job(overlay)
            except Exception:
                _LOG.exception("Preview update failed")
        root.after(16, self._pump, root, overlay)

    def show(self, preset: Preset, transform: TransformState, anchor: Point) -> None:
        """Only arm the global hooks after Tk successfully creates the preview."""
        if not self._ready.wait(3) or not self._thread.is_alive() or self._stopping.is_set():
            raise RuntimeError("预览窗口无法启动，请检查 Tcl/Tk 运行库。")
        shown: Future[None] = Future()

        def display(overlay: OverlayPreview) -> None:
            if not shown.set_running_or_notify_cancel():
                return
            try:
                overlay.show(preset, replace(transform), anchor)
            except PreviewTooComplex:
                shown.set_exception(PreviewTooComplex())
            except Exception as exc:
                _LOG.exception("Failed to show Tk preview")
                # Do not transfer a traceback retaining Tk widgets to the caller.
                shown.set_exception(RuntimeError(str(exc)))
            else:
                shown.set_result(None)

        self._jobs.put(display)
        try:
            shown.result(timeout=3)
        except FutureTimeoutError:
            if not shown.cancel():
                self.hide()
            raise

    def hide(self) -> None:
        self._jobs.put(OverlayPreview.hide)

    def update_position(self, anchor: Point) -> None:
        self._jobs.put(lambda overlay: overlay.update_position(anchor))

    def set_transform(self, transform: TransformState) -> None:
        snapshot = replace(transform)
        self._jobs.put(lambda overlay: overlay.set_transform(snapshot))

    def set_color(self, color: str) -> None:
        self._jobs.put(lambda overlay: overlay.set_color(color))

    def destroy(self) -> None:
        self._stopping.set()
        self._thread.join(timeout=4)
        if self._thread.is_alive():
            _LOG.warning("Preview thread did not exit in time")
