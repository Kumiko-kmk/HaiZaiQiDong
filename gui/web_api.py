"""pywebview JavaScript API bridge."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, Optional

import webview

from gui.app_service import AppService
from presets.models import valid_preset_id


class WebApi:
    def __init__(self, service: AppService) -> None:
        self._service = service
        self._window: Optional[webview.Window] = None
        self._draft_lock = threading.Lock()
        self._draft_revision = -1
        self._has_draft = False

    def bind_window(self, window: webview.Window) -> None:
        self._window = window

    def get_state(self) -> Dict[str, Any]:
        return self._service.get_state()

    def select_preset(self, preset_id: str) -> Dict[str, Any]:
        return self._service.select_preset(preset_id)

    def confirm_card(self, preset_id: str | None = None) -> Dict[str, Any]:
        return self._service.confirm_card(preset_id)

    def cancel_action(self) -> Dict[str, Any]:
        return self._service.cancel_action()

    def refresh_presets(self) -> Dict[str, Any]:
        return self._service.refresh_presets()

    def save_canvas_preset(self, payload: object) -> Dict[str, Any]:
        return self._service.save_canvas_preset(payload)

    def load_custom_preset_for_edit(self, preset_id: str) -> Dict[str, Any]:
        return self._service.load_custom_preset_for_edit(preset_id)

    def update_canvas_preset(self, preset_id: str, payload: object) -> Dict[str, Any]:
        return self._service.update_canvas_preset(preset_id, payload)

    def rename_custom_preset(self, preset_id: str, name: str) -> Dict[str, Any]:
        return self._service.rename_custom_preset(preset_id, name)

    def delete_custom_preset(self, preset_id: str) -> Dict[str, Any]:
        return self._service.delete_custom_preset(preset_id)

    def import_preset(self) -> Dict[str, Any]:
        if self._window is None:
            return self._service.get_state()
        result = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=("JSON files (*.json)", "All files (*.*)"),
        )
        if not result:
            return self._service.get_state()
        return self._service.import_json(Path(result[0]))

    def export_preset(self, preset_id: str) -> dict:
        if self._window is None or not valid_preset_id(preset_id):
            return {"status": "error", "message": "无法导出此预设。"}
        destination = self._window.create_file_dialog(
            webview.FileDialog.SAVE,
            save_filename=f"{preset_id}.json",
            file_types=("JSON files (*.json)",),
        )
        if not destination:
            return {"status": "cancelled"}
        # WinForms returns a string for save dialogs, other backends a tuple.
        if isinstance(destination, (tuple, list)):
            destination = destination[0]
        return self._service.export_json(preset_id, Path(destination))

    def load_svg_to_canvas(self) -> Dict[str, Any]:
        if self._window is None:
            return {
                "status": "error",
                "suggestedName": "",
                "strokes": [],
                "message": "程序窗口尚未就绪。",
            }
        result = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=("SVG files (*.svg)",),
        )
        if not result:
            return {
                "status": "cancelled",
                "suggestedName": "",
                "strokes": [],
                "message": "",
            }
        return self._service.load_svg_to_canvas(Path(result[0]))

    def set_topmost(self, enabled: bool) -> Dict[str, Any]:
        if self._window is not None and isinstance(enabled, bool):
            self._window.on_top = enabled
        return self._service.set_topmost(enabled)

    def set_draw_button(self, button: str) -> Dict[str, Any]:
        return self._service.set_draw_button(button)

    def set_preview_color(self, color: str) -> Dict[str, Any]:
        return self._service.set_preview_color(color)

    def set_canvas_draft(self, present: bool, revision: int) -> None:
        """The native close handler cannot synchronously query the WebView."""
        with self._draft_lock:
            if isinstance(present, bool) and isinstance(revision, int) and revision > self._draft_revision:
                self._draft_revision = revision
                self._has_draft = present

    def _allow_close(self) -> bool:
        with self._draft_lock:
            has_draft = self._has_draft
        if not has_draft:
            return True
        # No global click may use the confirmation dialog as a drawing anchor.
        self._service.cancel_action()
        return self._window is not None and bool(self._window.create_confirmation_dialog(
            "还在启动", "画布还有未保存的内容或可恢复的笔画。确定放弃草稿并退出吗？"
        ))

    def close_window(self, present: bool, revision: int) -> None:
        """Use the same native confirmation for the title button and Alt+F4."""
        self.set_canvas_draft(present, revision)
        if self._window is not None:
            self._window.destroy()
