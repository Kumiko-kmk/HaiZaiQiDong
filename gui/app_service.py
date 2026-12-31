"""UI-agnostic application service — core draw workflow without a UI toolkit."""

from __future__ import annotations

import base64
import binascii
import logging
import threading
import time
from functools import partial, wraps
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.curves.flatten import PreviewTooComplex
from core.draw_controller import DrawController, DrawResult, DrawSession
from core.input_router import InputRouter
from core.app_paths import bundle_root, history_log_path
from core.history import HistoryStore
from core.mouse_controller import MouseButton
from core.stroke_executor import DrawSettings
from core.preset_fit import MAX_ZOOM, MIN_ZOOM
from core.preferences import PREVIEW_COLOR_RE, Preferences
from core.transform import TransformState
from gui.overlay_bridge import OverlayBridge
from gui.state import AppState
from presets.models import MAX_CANVAS_POINTS, MAX_CANVAS_STROKES, Preset, valid_preset_id
from presets.registry import MAX_PREVIEW_BYTES, PNG_SIGNATURE, get_registry
from presets.svg_import import svg_title, svg_to_stroke_dicts

WINDOW_WIDTH = 480
WINDOW_HEIGHT = 297  # 1 : 0.618 golden ratio
WINDOW_MIN_WIDTH = 384
WINDOW_MIN_HEIGHT = 237  # keep 1 : 0.618 at minimum size

WindowBounds = Tuple[int, int, int, int]
UiNotifier = Callable[[Dict[str, Any]], None]
WindowBoundsProvider = Callable[[], Optional[WindowBounds]]
PRESET_PREVIEW_DIR = Path("web") / "assets" / "preset-previews"
MAX_SVG_BYTES = 2 * 1024 * 1024
_LOG = logging.getLogger(__name__)


def preset_preview_url(
    preset_id: str, custom_preview_path: Optional[Path] = None, *, is_custom: bool = False,
) -> str:
    if not valid_preset_id(preset_id):
        return ""
    filename = f"{preset_id}.png"
    if not is_custom and (bundle_root() / PRESET_PREVIEW_DIR / filename).is_file():
        return f"assets/preset-previews/{filename}"
    if isinstance(custom_preview_path, Path) and custom_preview_path.is_file():
        try:
            with custom_preview_path.open("rb") as handle:
                data = handle.read(MAX_PREVIEW_BYTES + 1)
            if len(data) > MAX_PREVIEW_BYTES or not data.startswith(PNG_SIGNATURE):
                return ""
            encoded = base64.b64encode(data).decode("ascii")
        except OSError:
            return ""
        return f"data:image/png;base64,{encoded}"
    return ""


def preset_to_dict(
    preset: Preset,
    custom_preview_path: Optional[Path] = None,
    *,
    is_custom: bool = False,
) -> Dict[str, Any]:
    preview = preset_preview_url(preset.id, custom_preview_path, is_custom=is_custom)
    return {
        "id": preset.id,
        "isCustom": is_custom,
        "name": preset.name,
        "description": preset.description or "简笔画预设",
        "tags": list(getattr(preset, "tags", ())),
        "strokes": [] if preview else [stroke.to_dict() for stroke in preset.strokes],
        "previewUrl": preview,
    }


def decode_png_data_url(value: object) -> bytes:
    prefix = "data:image/png;base64,"
    if not isinstance(value, str) or not value.startswith(prefix):
        raise ValueError("预览图格式无效。")
    if len(value) - len(prefix) > 4 * ((MAX_PREVIEW_BYTES + 2) // 3):
        raise ValueError("预览图过大，请适当简化图案。")
    encoded = value[len(prefix):]
    try:
        return base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("预览图格式无效。") from exc


def _synchronized(method):
    """pywebview invokes each request on a separate thread."""
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._state_lock:
            return method(self, *args, **kwargs)
    return guarded


class AppService:
    def __init__(self, *, settings_path: Path | None = None) -> None:
        self.registry = get_registry()
        self.router = InputRouter()
        self.draw_controller = DrawController(
            history=HistoryStore(log_path=history_log_path())
        )
        self.overlay_bridge = OverlayBridge()
        self.transform = TransformState()
        self.app_state = AppState.IDLE
        self._state_lock = threading.RLock()
        self._revision = 0
        self._session_id = 0
        self._stroke_index = 0
        self._progress_time = 0.0
        self._closing = False
        self.selected_preset: Optional[Preset] = None
        self.filtered_presets: List[Preset] = []
        self._settings_path = settings_path
        preferences = Preferences.load(settings_path)
        self.topmost = preferences.topmost
        self.draw_button = preferences.draw_button
        self.preview_color = preferences.preview_color
        self._running = False
        self._ui_notifier: Optional[UiNotifier] = None
        self._window_bounds: Optional[WindowBoundsProvider] = None
        self._tick_thread: Optional[threading.Thread] = None

    def set_ui_notifier(self, notifier: UiNotifier) -> None:
        self._ui_notifier = notifier

    def set_window_bounds_provider(self, provider: WindowBoundsProvider) -> None:
        self._window_bounds = provider

    @_synchronized
    def start(self) -> Dict[str, Any]:
        if self._closing:
            raise RuntimeError("窗口已关闭。")
        if self._running:
            return self.get_state()
        self._running = True
        self.overlay_bridge.set_color(self.preview_color)
        self.router.start_base()
        # The registry has just read the library during construction.
        state = self._use_loaded_presets()
        self._tick_thread = threading.Thread(target=self._tick_loop, daemon=True)
        self._tick_thread.start()
        return state

    def shutdown(self) -> None:
        with self._state_lock:
            if self._closing:
                return
            self._closing = True
            self._running = False
            self._ui_notifier = None
            self._exit_ready()
            self.app_state = AppState.IDLE
            self.draw_controller.cancel()
        self.router.stop()
        self.draw_controller.shutdown()
        self.overlay_bridge.destroy()

    @_synchronized
    def get_state(self) -> Dict[str, Any]:
        return self._build_state()

    @_synchronized
    def select_preset(self, preset_id: str) -> Dict[str, Any]:
        if self.app_state is not AppState.IDLE:
            return self._session_state("绘制中无法切换预设。")
        for preset in self.filtered_presets:
            if preset.id == preset_id:
                if preset is not self.selected_preset:
                    self._apply_preset(preset)
                break
        return self._session_state()

    @_synchronized
    def confirm_card(self, preset_id: str | None = None) -> Dict[str, Any]:
        if self._closing:
            return self._session_state()
        if self.app_state is AppState.IDLE:
            # Confirm the card the user actually clicked, even if the wheel's
            # earlier selection requests arrived out of order.
            if preset_id is not None:
                preset = next((p for p in self.filtered_presets if p.id == preset_id), None)
                if preset is None:
                    return self._build_state(message="该预设已不存在，请重新选择。")
                if preset is not self.selected_preset:
                    self._apply_preset(preset)
            return self._enter_ready()
        if self.app_state is AppState.READY and preset_id is None:
            self._cancel_ready()
        return self._session_state()

    @_synchronized
    def cancel_action(self) -> Dict[str, Any]:
        if self.app_state is AppState.READY:
            self._cancel_ready()
        elif self.app_state is AppState.DRAWING:
            self._request_termination()
        return self._session_state()

    @_synchronized
    def refresh_presets(self) -> Dict[str, Any]:
        if self.app_state is not AppState.IDLE:
            return self._build_state(message="请先结束当前绘制状态，再刷新预设。")
        self.registry.reload()
        return self._use_loaded_presets()

    def _use_loaded_presets(self) -> Dict[str, Any]:
        self.filtered_presets = self.registry.list_presets()
        selected_id = self.selected_preset.id if self.selected_preset else None
        self.selected_preset = next(
            (p for p in self.filtered_presets if p.id == selected_id),
            self.filtered_presets[0] if self.filtered_presets else None,
        )
        self._reset_transform()
        skipped = self.registry.skipped_count
        message = f"已跳过 {skipped} 个无效或重复的预设，详情见运行日志。" if skipped else None
        return self._build_state(message=message)

    @_synchronized
    def import_json(self, path: Path) -> Dict[str, Any]:
        if self.app_state is not AppState.IDLE:
            return self._build_state(message="请先结束当前绘制状态，再导入预设。")
        try:
            preset = self.registry.import_json(path)
            self.filtered_presets = self.registry.list_presets()
            self._apply_preset(preset)
            state = self._build_state(message=f"已导入预设「{preset.name}」。")
            state["importedPresetId"] = preset.id
            return state
        except Exception as exc:
            return self._build_state(message=f"导入失败：{exc}")

    @_synchronized
    def export_json(self, preset_id: str, destination: Path) -> dict:
        if self.app_state is not AppState.IDLE:
            return {"status": "error", "message": "请先结束当前绘制状态。"}
        try:
            self.registry.export_json(preset_id, destination)
            return {"status": "exported", "message": f"已导出到 {destination.name}。"}
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
            return {"status": "error", "message": f"导出失败：{exc}"}

    def load_svg_to_canvas(self, path: Path) -> Dict[str, Any]:
        """Parse an SVG into an editable canvas draft without persisting it."""
        if self.app_state is not AppState.IDLE:
            return {
                "status": "error",
                "suggestedName": "",
                "strokes": [],
                "message": "请先结束当前绘制状态，再上传 SVG。",
            }
        try:
            if path.suffix.lower() != ".svg":
                raise ValueError("请选择 SVG 文件。")
            with path.open("rb") as handle:
                raw = handle.read(MAX_SVG_BYTES + 1)
            if len(raw) > MAX_SVG_BYTES:
                raise ValueError("SVG 文件过大，不能超过 2 MB。")
            try:
                svg_text = raw.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValueError("SVG 必须使用 UTF-8 编码。") from exc

            suggested_name = svg_title(svg_text) or path.stem
            strokes = svg_to_stroke_dicts(svg_text)
            if len(strokes) > MAX_CANVAS_STROKES:
                raise ValueError(f"SVG 轮廓数量过多，不能超过 {MAX_CANVAS_STROKES} 笔。")
            segment_count = sum(len(stroke.get("segments", [])) for stroke in strokes)
            if segment_count > MAX_CANVAS_POINTS:
                raise ValueError("SVG 路径过于复杂，请适当简化后重试。")
            return {
                "status": "loaded",
                "suggestedName": suggested_name[:40],
                "strokes": strokes,
                "message": f"SVG“{suggested_name}”已载入画布。",
            }
        except Exception as exc:
            return {
                "status": "error",
                "suggestedName": "",
                "strokes": [],
                "message": f"SVG 加载失败: {exc}",
            }

    @_synchronized
    def save_canvas_preset(self, payload: object) -> Dict[str, Any]:
        if self.app_state is not AppState.IDLE:
            return self._build_state(message="请先结束当前绘制状态，再保存画布。")
        if not isinstance(payload, dict):
            return self._build_state(message="保存失败: 画布数据无效。")
        try:
            preview_png = decode_png_data_url(payload.get("previewDataUrl"))
            preset = self.registry.create_canvas_preset(
                name=str(payload.get("name", "")),
                strokes=payload.get("strokes"),
                canvas_width=float(payload.get("canvasWidth", 0)),
                canvas_height=float(payload.get("canvasHeight", 0)),
                preview_png=preview_png,
            )
            self.filtered_presets = self.registry.list_presets()
            self._apply_preset(preset)
            state = self._build_state(message=f"预设「{preset.name}」已保存到“其他”。")
            state["savedPresetId"] = preset.id
            return state
        except Exception as exc:
            return self._build_state(message=f"保存失败: {exc}")

    @_synchronized
    def load_custom_preset_for_edit(self, preset_id: str) -> Dict[str, Any]:
        if self.app_state is not AppState.IDLE:
            return {
                "status": "error",
                "presetId": "",
                "suggestedName": "",
                "strokes": [],
                "message": "请先结束当前绘制状态，再更改预设。",
            }
        try:
            preset = self.registry.get_editable_custom_preset(preset_id)
            return {
                "status": "loaded",
                "presetId": preset.id,
                "suggestedName": preset.name,
                "strokes": [stroke.to_dict() for stroke in preset.strokes],
                "message": f"预设「{preset.name}」已载入画布，保存后将更新原预设。",
            }
        except Exception as exc:
            return {
                "status": "error",
                "presetId": "",
                "suggestedName": "",
                "strokes": [],
                "message": f"更改失败: {exc}",
            }

    @_synchronized
    def update_canvas_preset(self, preset_id: str, payload: object) -> Dict[str, Any]:
        if self.app_state is not AppState.IDLE:
            return self._build_state(message="请先结束当前绘制状态，再保存画布。")
        if not isinstance(payload, dict):
            return self._build_state(message="更改失败: 画布数据无效。")
        try:
            preview_png = decode_png_data_url(payload.get("previewDataUrl"))
            preset = self.registry.update_canvas_preset(
                preset_id,
                name=str(payload.get("name", "")),
                strokes=payload.get("strokes"),
                canvas_width=float(payload.get("canvasWidth", 0)),
                canvas_height=float(payload.get("canvasHeight", 0)),
                preview_png=preview_png,
            )
            self.filtered_presets = self.registry.list_presets()
            self._apply_preset(preset)
            state = self._build_state(message=f"预设「{preset.name}」已更新。")
            state["updatedPresetId"] = preset.id
            return state
        except Exception as exc:
            return self._build_state(message=f"更改失败: {exc}")

    @_synchronized
    def rename_custom_preset(self, preset_id: str, name: str) -> Dict[str, Any]:
        if self.app_state is not AppState.IDLE:
            return self._build_state(message="请先结束当前绘制状态，再管理预设。")
        try:
            preset = self.registry.rename_custom_preset(preset_id, name)
            self.filtered_presets = self.registry.list_presets()
            if self.selected_preset is not None and self.selected_preset.id == preset.id:
                self._apply_preset(preset)
            state = self._build_state(message=f"预设已重命名为「{preset.name}」。")
            state["renamedPresetId"] = preset.id
            return state
        except Exception as exc:
            return self._build_state(message=f"重命名失败: {exc}")

    @_synchronized
    def delete_custom_preset(self, preset_id: str) -> Dict[str, Any]:
        if self.app_state is not AppState.IDLE:
            return self._build_state(message="请先结束当前绘制状态，再管理预设。")
        try:
            preset = self.registry.delete_custom_preset(preset_id)
            if self.selected_preset is not None and self.selected_preset.id == preset.id:
                self.selected_preset = None
            self.filtered_presets = self.registry.list_presets()
            if self.selected_preset is None:
                if self.filtered_presets:
                    self._apply_preset(self.filtered_presets[0])
                else:
                    self.transform = TransformState()
            state = self._build_state(message=f"预设「{preset.name}」已删除。")
            state["deletedPresetId"] = preset.id
            return state
        except Exception as exc:
            return self._build_state(message=f"删除失败: {exc}")

    def _save_preferences(self) -> dict:
        if self._settings_path is not None:
            try:
                Preferences(self.topmost, self.draw_button, self.preview_color).save(self._settings_path)
            except OSError:
                _LOG.warning("Unable to save preferences", exc_info=True)
                return self._session_state("设置仅在本次运行有效，请检查用户目录的写入权限。")
        return self._session_state()

    @_synchronized
    def set_topmost(self, enabled: bool) -> Dict[str, Any]:
        if not isinstance(enabled, bool):
            return self._session_state("无效的置顶设置。")
        self.topmost = enabled
        return self._save_preferences()

    @_synchronized
    def set_draw_button(self, button: str) -> Dict[str, Any]:
        try:
            self.draw_button = MouseButton(str(button).strip().lower())
        except ValueError:
            return self._session_state("无效的绘制方式。")
        return self._save_preferences()

    @_synchronized
    def set_preview_color(self, color: str) -> Dict[str, Any]:
        clean_color = str(color).strip()
        if PREVIEW_COLOR_RE.fullmatch(clean_color) is None:
            return self._session_state("无效的预览颜色。")
        self.preview_color = clean_color.upper()
        self.overlay_bridge.set_color(self.preview_color)
        return self._save_preferences()

    def _tick_loop(self) -> None:
        last_position = None
        while self._running:
            if self.app_state is AppState.READY:
                position = self.router.position
                if position != last_position:
                    self.overlay_bridge.update_position(position)
                    last_position = position
            else:
                last_position = None
            time.sleep(0.025)

    def _apply_preset(self, preset: Preset) -> None:
        if self.app_state in (AppState.DRAWING, AppState.TERMINATING):
            return
        self.transform = TransformState.for_preset(preset)
        self.selected_preset = preset

    def _reset_transform(self) -> None:
        if self.selected_preset is not None:
            self.transform = TransformState.for_preset(self.selected_preset)
        else:
            self.transform = TransformState()

    def _panel_hit_test(self, x: float, y: float) -> bool:
        if self._window_bounds is None:
            return False
        bounds = self._window_bounds()
        if bounds is None:
            return True  # Ignore clicks while the native window is unavailable.
        left, top, width, height = bounds
        return left <= x < left + width and top <= y < top + height

    def _enter_ready(self) -> Dict[str, Any]:
        if self.selected_preset is None:
            return self._build_state(message="请先选择简笔画预设。")
        try:
            self.router.refresh_position()
            self.overlay_bridge.show(self.selected_preset, self.transform, self.router.position)
        except PreviewTooComplex as exc:
            self.overlay_bridge.hide()
            self.app_state = AppState.IDLE
            return self._session_state(str(exc))
        except Exception:
            _LOG.exception("Unable to display drawing preview")
            self.overlay_bridge.hide()
            self.app_state = AppState.IDLE
            return self._build_state(message="无法显示预览，已取消绘制。请检查运行日志。")
        self.app_state = AppState.READY
        self._session_id += 1
        _LOG.info("ready entered preset=%s", self.selected_preset.id)
        self.router.enable_ready_mode(
            panel_hit_test=self._panel_hit_test,
            on_anchor=partial(self._on_anchor, session_id=self._session_id),
            on_scale=self._on_scale,
            on_rotation=self._on_rotation,
            on_cancel=partial(self._cancel_session, self._session_id),
        )
        self._notify_ui()
        return self._session_state()

    def _exit_ready(self) -> None:
        self.router.disable_ready_mode()
        self.overlay_bridge.hide()

    @_synchronized
    def _cancel_ready(self) -> None:
        if self.app_state is not AppState.READY:
            return
        self._exit_ready()
        self.app_state = AppState.IDLE
        self._reset_transform()
        self._notify_ui()

    @_synchronized
    def _cancel_session(self, session_id: int) -> None:
        if self._session_id == session_id:
            self.cancel_action()

    @_synchronized
    def _on_anchor(self, anchor, *, session_id: int | None = None) -> None:
        if session_id is not None and session_id != self._session_id:
            return
        if self.app_state is not AppState.READY or self.selected_preset is None:
            return
        _LOG.info("anchor accepted x=%.1f y=%.1f", anchor[0], anchor[1])
        self._start_draw(anchor)

    def _build_settings(self) -> DrawSettings:
        preset = self.selected_preset
        assert preset is not None
        return DrawSettings(
            transform=self.transform,
            button=self.draw_button,
        )

    @_synchronized
    def _start_draw(self, anchor) -> None:
        preset = self.selected_preset
        if preset is None:
            return
        session = DrawSession(preset=preset, anchor=anchor, settings=self._build_settings())
        if not self.router.enable_drawing_mode(on_cancel=partial(self._cancel_session, self._session_id)):
            self._cancel_ready()
            return
        self.overlay_bridge.hide()
        self.app_state = AppState.DRAWING
        self._stroke_index = 0
        self._progress_time = 0.0
        try:
            started = self.draw_controller.start(
                session, on_progress=self._on_progress, on_finish=self._on_draw_finish
            )
        except Exception:
            _LOG.exception("Unable to start drawing worker")
            started = False
        if not started:
            self.router.disable_drawing_mode()
            self.app_state = AppState.IDLE
            self._reset_transform()
        _LOG.info("draw start preset=%s anchor=%s started=%s", preset.id, anchor, started)
        self._notify_ui(message=None if started else "无法开始绘制，请重试。")

    @_synchronized
    def _on_progress(self, stroke_index: int, total: int) -> None:
        if self.app_state is not AppState.DRAWING:
            return
        self._stroke_index = stroke_index
        now = time.monotonic()
        if now - self._progress_time >= 0.12 or stroke_index == total:
            self._progress_time = now
            self._notify_ui()

    @_synchronized
    def _on_draw_finish(self, result: DrawResult) -> None:
        self.router.disable_drawing_mode()
        self.app_state = AppState.IDLE
        self._stroke_index = 0
        self._reset_transform()
        _LOG.info(
            "draw finish outcome=%s events=%s failure=%s",
            result.outcome.value, result.event_count, result.failure_code,
        )
        self._notify_ui(message=result.message, history=True)

    @_synchronized
    def _request_termination(self) -> None:
        if self.app_state is not AppState.DRAWING:
            return
        self.app_state = AppState.TERMINATING
        self.draw_controller.cancel()
        self._notify_ui()

    @_synchronized
    def _on_scale(self, factor: float) -> None:
        if self.app_state is not AppState.READY:
            return
        self.transform.zoom *= factor
        self.transform.clamp_zoom()
        if self.selected_preset is not None:
            self.overlay_bridge.set_transform(self.transform)
        self._notify_ui()

    @_synchronized
    def _on_rotation(self, delta_deg: float) -> None:
        if self.app_state is not AppState.READY:
            return
        self.transform.rotation_deg = (self.transform.rotation_deg + delta_deg) % 360
        if self.selected_preset is not None:
            self.overlay_bridge.set_transform(self.transform)
        self._notify_ui()

    def _history_state(self) -> list[dict]:
        history = []
        for entry in self.draw_controller.history.list_entries():
            history.append(
                {
                    "presetName": entry.preset_name,
                    "status": entry.status,
                    "time": entry.timestamp.strftime("%m-%d %H:%M"),
                    "timestamp": entry.timestamp.isoformat(timespec="seconds"),
                    "scale": round(entry.scale, 1),
                    "drawButton": entry.draw_button,
                    "durationSec": round(entry.duration_sec, 1),
                    "failureCode": entry.failure_code,
                    "message": entry.message,
                    "eventCount": entry.event_count,
                }
            )
        return history

    def _build_state(self, *, message: Optional[str] = None) -> Dict[str, Any]:
        return {
            **self._session_state(message),
            "presets": [
                preset_to_dict(
                    p, self.registry.preview_path(p.id), is_custom=self.registry.is_custom(p.id) is True,
                )
                for p in self.filtered_presets
            ],
            "libraryCount": len(self.filtered_presets),
            "history": self._history_state(),
        }

    def _session_state(self, message: str | None = None) -> Dict[str, Any]:
        self._revision += 1
        preset = self.selected_preset
        return {
            "revision": self._revision,
            "appState": self.app_state.name.lower(),
            "selectedPresetId": preset.id if preset else None,
            "strokeIndex": self._stroke_index,
            "strokeCount": len(preset.strokes) if preset else 0,
            "topmost": self.topmost,
            "previewColor": self.preview_color,
            "drawButton": self.draw_button.value,
            "cardsEnabled": self.app_state is AppState.IDLE,
            "message": message,
            "transform": {
                "zoom": round(self.transform.zoom, 2),
                "rotationDeg": round(self.transform.rotation_deg, 1),
                "minZoom": MIN_ZOOM,
                "maxZoom": MAX_ZOOM,
                "effectiveScale": round(self.transform.scale, 2),
            },
        }

    def _notify_ui(self, *, message: Optional[str] = None, history: bool = False) -> None:
        if self._ui_notifier is not None:
            state = self._session_state(message)
            if history:
                state["history"] = self._history_state()
            self._ui_notifier(state)
