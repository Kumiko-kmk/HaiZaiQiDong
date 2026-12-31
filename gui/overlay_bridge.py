"""Own Tk on a dedicated thread, away from the WebView and input callbacks."""

from __future__ import annotations

import logging
import queue
import threading
from concurrent.futures import Future
from dataclasses import replace
from typing import Callable, Optional

from gui.tk_env import ensure_tcl_tk_env

ensure_tcl_tk_env()

import tkinter as tk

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

        def pump() -> None:
            if self._stopping.is_set():
                overlay.destroy()
                root.destroy()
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
            root.after(16, pump)

        root.after(0, pump)
        root.mainloop()

    def show(self, preset: Preset, transform: TransformState, anchor: Point) -> None:
        """Only arm the global hooks after Tk successfully creates the preview."""
        if not self._ready.wait(3) or not self._thread.is_alive() or self._stopping.is_set():
            raise RuntimeError("预览窗口无法启动，请检查 Tcl/Tk 运行库。")
        shown: Future[None] = Future()

        def display(overlay: OverlayPreview) -> None:
            try:
                overlay.show(preset, replace(transform), anchor)
            except Exception as exc:
                shown.set_exception(exc)
            else:
                shown.set_result(None)

        self._jobs.put(display)
        shown.result(timeout=3)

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
        self._thread.join(timeout=1)
