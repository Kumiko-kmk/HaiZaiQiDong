"""pywebview desktop shell loading the HTML frontend."""

from __future__ import annotations

import ctypes
import json
import logging
import queue
import sys
import threading
from ctypes import wintypes
from pathlib import Path

import webview

from core.app_paths import user_data_root
from gui.app_service import (
    WINDOW_HEIGHT,
    WINDOW_MIN_HEIGHT,
    WINDOW_MIN_WIDTH,
    WINDOW_WIDTH,
    AppService,
)
from gui.web_api import WebApi

_LOG = logging.getLogger(__name__)
_SERVICE: AppService | None = None
_API: WebApi | None = None
_WINDOW: webview.Window | None = None


def _resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "web"
    return Path(__file__).resolve().parent.parent / "web"


def _notify_ui(state: dict) -> None:
    if _WINDOW is None:
        return
    payload = json.dumps(state, ensure_ascii=False, allow_nan=False)
    _WINDOW.run_js(f"window.app && window.app.onStateUpdate({payload})")


def _dispatch_updates(updates: queue.SimpleQueue) -> None:
    """WebView calls are synchronous. Keep them off the input and draw threads."""
    while (state := updates.get()) is not None:
        try:
            _notify_ui(state)
        except Exception:
            _LOG.exception("Unable to update the WebView")


def _native_bounds(handle: int):
    """pynput reports desktop pixels, pywebview 6 reports logical pixels."""
    rect = wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(rect)):
        return None
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def run_app() -> None:
    global _SERVICE, _API, _WINDOW

    index_html = _resource_dir() / "index.html"
    if not index_html.is_file():
        raise FileNotFoundError(f"Web UI not found: {index_html}")

    service = AppService(settings_path=user_data_root() / "settings.json")
    api = WebApi(service)
    _SERVICE = service
    _API = api

    updates = queue.SimpleQueue()
    service.set_ui_notifier(updates.put)

    window = webview.create_window(
        "HaiZaiQiDong",
        url=index_html.as_uri(),
        js_api=api,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT),
        resizable=True,
        frameless=True,
        easy_drag=False,
        shadow=True,
        on_top=service.topmost,
        background_color="#F4F2EE",
    )
    _WINDOW = window
    api.bind_window(window)

    threading.Thread(
        target=_dispatch_updates, args=(updates,), daemon=True, name="webview-updates"
    ).start()

    startup_errors = []
    stopped = False

    def on_initialized(renderer: str) -> bool:
        # pywebview can silently fall back to MSHTML even when Edge is requested.
        if renderer != "edgechromium":
            startup_errors.append(RuntimeError("请安装或修复 Microsoft Edge WebView2 运行库后重试。"))
            return False
        return True

    def on_loaded() -> None:
        try:
            # Capture the HWND once. The low-level hook must not call into WebView2.
            handle = window.native.Handle.ToInt64()
            service.set_window_bounds_provider(lambda: _native_bounds(handle))
            state = service.start()
            if not stopped:
                _notify_ui(state)
                _LOG.info("Desktop ready with %d presets", state["libraryCount"])
        except Exception as exc:
            if stopped:
                return
            _LOG.exception("Unable to start desktop services")
            startup_errors.append(RuntimeError(str(exc)))
            window.destroy()

    def shutdown() -> None:
        nonlocal stopped
        if stopped:
            return
        stopped = True
        _LOG.info("Closing desktop")
        service.shutdown()
        updates.put(None)
        _LOG.info("Input and preview shutdown complete")

    def on_closing() -> bool:
        try:
            if not api._allow_close():
                return False
        except Exception:
            _LOG.exception("Unable to confirm closing with a draft")
            return False
        shutdown()
        return True

    window.events.initialized += on_initialized
    window.events.loaded += on_loaded
    window.events.closing += on_closing
    try:
        webview.start(debug=False)
    finally:
        shutdown()
    if startup_errors:
        raise startup_errors[0]
    _LOG.info("WebView event loop finished")
