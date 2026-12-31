"""Load, import, and list sketch presets."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from core.atomic_files import replace_bytes
from core.app_paths import custom_presets_dir, presets_data_dir
from presets.models import MAX_CANVAS_POINTS, MAX_CANVAS_STROKES, Preset, valid_preset_id

_LOG = logging.getLogger(__name__)


OWNER_TAG_ORDER = ("战士", "猎手", "储君", "骨妹", "鸡煲", "其他")
_OWNER_TAG_RANK = {tag: index for index, tag in enumerate(OWNER_TAG_ORDER)}
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_PREVIEW_BYTES = 2 * 1024 * 1024
_PREVIEW_TOO_LARGE = "已有预览图超过 2 MB，请先移走该文件或另存为新预设。"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _clean_preset_name(name: object) -> str:
    clean_name = str(name).strip()
    if not clean_name:
        raise ValueError("预设名称不能为空。")
    if len(clean_name) > 40:
        raise ValueError("预设名称不能超过 40 个字符。")
    return clean_name


def _preset_sort_key(preset: Preset) -> tuple[int, bool, int, str]:
    owner_tag = preset.tags[0] if preset.tags else ""
    owner_rank = _OWNER_TAG_RANK.get(owner_tag, len(OWNER_TAG_ORDER))
    missing_order = preset.menu_order is None
    menu_order = preset.menu_order if preset.menu_order is not None else 0
    return owner_rank, missing_order, menu_order, preset.id


def _read_json(path: Path) -> tuple[dict, bytes]:
    """Parse and fingerprint the same bytes, including unrecognized metadata."""
    with path.open("rb") as handle:
        raw = handle.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("JSON 文件过大，不能超过 8 MB。")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("预设文件必须是 JSON 对象。")
    return data, hashlib.sha256(raw).digest()


def _json_bytes(data: dict) -> bytes:
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("JSON 文件过大，不能超过 8 MB。")
    return raw


class PresetRegistry:
    def __init__(
        self,
        data_dir: Optional[Path] = None,
        custom_data_dir: Optional[Path] = None,
    ) -> None:
        self._data_dir = data_dir or presets_data_dir()
        self._custom_data_dir = custom_data_dir or (
            self._data_dir if data_dir is not None else custom_presets_dir()
        )
        self._presets: Dict[str, Preset] = {}
        self._custom_root = self._custom_data_dir.resolve()
        self._custom_paths: Dict[str, Path] = {}
        self._snapshots: Dict[str, bytes] = {}
        self.reload()

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def preview_dir(self) -> Path:
        return self._custom_data_dir / "_previews"

    def _preview_target(self, preset: Preset) -> Path:
        if not valid_preset_id(preset.id):
            raise ValueError("预设 id 无效。")
        # An id may be reused after deletion, or an existing JSON file edited
        # outside the program. Only associate a cache entry with this drawing.
        # Old id-only thumbnails stay untouched. The card can render vectors.
        path = self.preview_dir / f"v2-{preset.drawing_key}.png"
        # resolve() also follows NTFS junctions on supported Python versions.
        if (self.preview_dir.is_symlink()
                or self.preview_dir.resolve() != self._custom_root / "_previews"
                or path.is_symlink() or path.resolve() != self._custom_root / "_previews" / path.name):
            raise ValueError("预览图路径不安全，请检查 _previews 文件夹。")
        return path

    def preview_path(self, preset_id: str) -> Optional[Path]:
        try:
            if not valid_preset_id(preset_id) or not self.is_custom(preset_id) or not self.preview_dir.is_dir():
                return None
            path = self._preview_target(self._presets[preset_id])
            return path if path.is_file() else None
        except (OSError, RuntimeError, ValueError):
            return None

    @staticmethod
    def _remove_preview(preview: Optional[Path]) -> None:
        if preview is not None:
            try:
                preview.unlink(missing_ok=True)
            except OSError as exc:
                _LOG.warning("Unable to remove preview %s: %s", preview.name, exc)

    def reload(self) -> None:
        # Publish a new library only after reading all files. Built-ins always
        # win duplicate IDs, including case-only collisions on Windows.
        presets: Dict[str, Preset] = {}
        custom_paths: Dict[str, Path] = {}
        snapshots: Dict[str, bytes] = {}
        seen = set()
        skipped = 0
        directories = [self._data_dir]
        if self._custom_data_dir.resolve() != self._data_dir.resolve():
            directories.append(self._custom_data_dir)
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)
            for path in sorted(directory.glob("*.json")):
                try:
                    if path.is_symlink():
                        raise ValueError("预设文件不能是符号链接。")
                    data, digest = _read_json(path)
                    preset = Preset.from_dict(data)
                    if preset.id.casefold() in seen:
                        raise ValueError("预设 id 重复。")
                except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
                    skipped += 1
                    _LOG.warning("Skipping preset %s: %s", path.name, exc)
                    continue
                presets[preset.id] = preset
                seen.add(preset.id.casefold())
                if directory == self._custom_data_dir and (
                    len(directories) > 1 or "自定义" in preset.tags
                ):
                    custom_paths[preset.id] = path
                    snapshots[preset.id] = digest
        self._presets = presets
        self._custom_paths = custom_paths
        self._snapshots = snapshots
        self.skipped_count = skipped

    def list_presets(self) -> List[Preset]:
        return sorted(self._presets.values(), key=_preset_sort_key)

    def is_custom(self, preset_id: str) -> bool:
        return preset_id in self._custom_paths

    def import_json(self, source_path: Path) -> Preset:
        if source_path.suffix.lower() != ".json":
            raise ValueError("请选择 JSON 文件。")
        data, _ = _read_json(source_path)
        preset = Preset.from_dict(data)
        if any(identifier.casefold() == preset.id.casefold() for identifier in self._presets):
            raise ValueError("预设 id 已存在，请更改文件中的 id 后重试。")
        tags = list(preset.tags or ("其他",))
        if "自定义" not in tags:
            tags.append("自定义")
        data["tags"] = tags
        preset = Preset.from_dict(data)
        if self._custom_data_dir.resolve() != self._custom_root:
            raise ValueError("预设库路径已更改，请重新启动。")
        target = self._custom_data_dir / f"{preset.id}.json"
        content = _json_bytes(data)
        # Save only the verified snapshot, never re-open the source for copying.
        try:
            handle = target.open("xb")
        except FileExistsError as exc:
            raise ValueError("预设文件已存在，请更改文件中的 id 后重试。") from exc
        try:
            with handle:
                handle.write(content)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        self._presets[preset.id] = preset
        self._custom_paths[preset.id] = target
        self._snapshots[preset.id] = hashlib.sha256(content).digest()
        return preset

    def create_canvas_preset(
        self,
        *,
        name: str,
        strokes: object,
        canvas_width: float,
        canvas_height: float,
        preview_png: bytes,
    ) -> Preset:
        """Validate and persist a lightweight polyline preset drawn in the UI."""
        clean_name, normalized_strokes = self._prepare_canvas_content(
            name=name,
            strokes=strokes,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            preview_png=preview_png,
        )
        preset_id = f"custom_{uuid.uuid4().hex[:16]}"
        preset_dict = {
            "id": preset_id,
            "name": clean_name,
            "version": 1,
            "description": "由画布创建",
            "tags": ["其他", "自定义"],
            "strokes": normalized_strokes,
        }
        preset = Preset.from_dict(preset_dict)
        self._persist_canvas_preset(preset, preset_dict, preview_png)
        return preset

    def update_canvas_preset(
        self,
        preset_id: str,
        *,
        name: str,
        strokes: object,
        canvas_width: float,
        canvas_height: float,
        preview_png: bytes,
    ) -> Preset:
        """Replace an editable custom preset while preserving its identifier."""
        path, data = self._managed_custom_file(preset_id, "更改")

        clean_name, normalized_strokes = self._prepare_canvas_content(
            name=name,
            strokes=strokes,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            preview_png=preview_png,
        )
        data["name"] = clean_name
        data["strokes"] = normalized_strokes
        preset = Preset.from_dict(data)
        if preset.id != str(preset_id):
            raise ValueError("预设标识不匹配。")
        self._persist_canvas_preset(preset, data, preview_png, json_target=path)
        return preset

    def get_editable_custom_preset(self, preset_id: str) -> Preset:
        self._managed_custom_file(preset_id, "更改")
        return self._presets[str(preset_id)]

    def export_json(self, preset_id: str, destination: Path) -> None:
        """Export a self-contained vector preset, including any extra metadata."""
        _, data = self._managed_custom_file(preset_id, "导出")
        if destination.suffix.lower() != ".json":
            raise ValueError("请以 .json 为后缀保存。")
        if destination.is_symlink() or any(
            destination.resolve().is_relative_to(directory.resolve())
            for directory in (self._custom_data_dir, self._data_dir)
        ):
            raise ValueError("请选择预设库之外的文件夹，避免覆盖已有预设。")
        replace_bytes(destination, _json_bytes(data))

    def _prepare_canvas_content(
        self,
        *,
        name: str,
        strokes: object,
        canvas_width: float,
        canvas_height: float,
        preview_png: bytes,
    ) -> tuple[str, list[dict]]:
        clean_name = _clean_preset_name(name)
        if not math.isfinite(canvas_width) or not math.isfinite(canvas_height):
            raise ValueError("画布尺寸无效。")
        if canvas_width <= 0 or canvas_height <= 0:
            raise ValueError("画布尺寸无效。")
        if not isinstance(strokes, list) or not strokes:
            raise ValueError("请先在画布上绘制图案。")
        if len(strokes) > MAX_CANVAS_STROKES:
            raise ValueError("笔画数量过多，请适当简化图案。")
        if not isinstance(preview_png, bytes) or not preview_png.startswith(PNG_SIGNATURE):
            raise ValueError("预览图格式无效。")
        if len(preview_png) > MAX_PREVIEW_BYTES:
            raise ValueError("预览图过大，请适当简化图案。")

        canvas_strokes: list[list[list[float]]] = []
        point_count = 0
        for raw_stroke in strokes:
            points = self._normalize_canvas_stroke(
                raw_stroke,
                canvas_width=canvas_width,
                canvas_height=canvas_height,
            )
            if not points:
                continue
            point_count += len(points)
            if point_count > MAX_CANVAS_POINTS:
                raise ValueError("采样点过多，请适当简化图案。")
            canvas_strokes.append(points)

        if not canvas_strokes:
            raise ValueError("请先在画布上绘制图案。")

        all_points = [point for stroke in canvas_strokes for point in stroke]
        min_x = min(point[0] for point in all_points)
        max_x = max(point[0] for point in all_points)
        min_y = min(point[1] for point in all_points)
        max_y = max(point[1] for point in all_points)
        center_x = (min_x + max_x) / 2.0
        center_y = (min_y + max_y) / 2.0
        normalized_strokes = [
            {
                "segments": [
                    {
                        "type": "polyline",
                        "points": [
                            [round(point[0] - center_x, 3), round(point[1] - center_y, 3)]
                            for point in stroke
                        ],
                    }
                ]
            }
            for stroke in canvas_strokes
        ]
        return clean_name, normalized_strokes

    def _persist_canvas_preset(
        self,
        preset: Preset,
        preset_dict: dict,
        preview_png: bytes,
        *,
        json_target: Optional[Path] = None,
    ) -> None:
        old_thumbnail = self.preview_path(preset.id)
        preview_target = self._preview_target(preset)
        if (old_thumbnail is not None and old_thumbnail != preview_target
                and old_thumbnail.stat().st_size > MAX_PREVIEW_BYTES):
            raise ValueError(_PREVIEW_TOO_LARGE)
        self.preview_dir.mkdir(parents=True, exist_ok=True)
        json_target = json_target or self._custom_data_dir / f"{preset.id}.json"
        content = _json_bytes(preset_dict)
        previous_preview = None
        if preview_target.is_file():
            with preview_target.open("rb") as handle:
                previous_preview = handle.read(MAX_PREVIEW_BYTES + 1)
            if len(previous_preview) > MAX_PREVIEW_BYTES:
                raise ValueError(_PREVIEW_TOO_LARGE)
        replace_bytes(preview_target, preview_png)
        try:
            replace_bytes(json_target, content)
        except OSError:
            # JSON is authoritative and has not been replaced. Only the preview
            # needs rolling back, never rewrite a working preset in place.
            try:
                if previous_preview is None:
                    preview_target.unlink(missing_ok=True)
                else:
                    replace_bytes(preview_target, previous_preview)
            except OSError:
                _LOG.exception("Unable to restore preview %s", preview_target.name)
            raise
        if old_thumbnail != preview_target:
            self._remove_preview(old_thumbnail)
        self._presets[preset.id] = preset
        self._custom_paths[preset.id] = json_target
        self._snapshots[preset.id] = hashlib.sha256(content).digest()

    def rename_custom_preset(self, preset_id: str, name: object) -> Preset:
        path, data = self._managed_custom_file(preset_id, "重命名")
        clean_name = _clean_preset_name(name)
        data["name"] = clean_name
        preset = Preset.from_dict(data)
        if preset.id != str(preset_id):
            raise ValueError("预设标识不匹配。")

        content = _json_bytes(data)
        replace_bytes(path, content)
        self._snapshots[preset.id] = hashlib.sha256(content).digest()
        self._presets[preset.id] = preset
        return preset

    def delete_custom_preset(self, preset_id: str) -> Preset:
        path, _ = self._managed_custom_file(preset_id, "删除")
        preset = self._presets[str(preset_id)]
        path.unlink()
        self._remove_preview(self.preview_path(preset.id))
        self._presets.pop(preset.id, None)
        self._custom_paths.pop(preset.id, None)
        self._snapshots.pop(preset.id, None)
        return preset

    def _managed_custom_file(self, preset_id: str, action: str) -> tuple[Path, dict]:
        path = self._custom_paths.get(preset_id)
        if (path is None or path.is_symlink() or not path.is_file()
                or path.resolve().parent != self._custom_root):
            raise ValueError(f"只能{action}自定义预设。")
        data, digest = _read_json(path)
        if digest != self._snapshots.get(preset_id):
            raise ValueError("预设文件已在外部更改。请先另存草稿，再重启程序。")
        return path, data

    @staticmethod
    def _normalize_canvas_stroke(
        raw_stroke: object,
        *,
        canvas_width: float,
        canvas_height: float,
    ) -> list[list[float]]:
        if not isinstance(raw_stroke, list):
            return []
        points: list[list[float]] = []
        last: tuple[float, float] | None = None
        for raw_point in raw_stroke:
            if not isinstance(raw_point, Sequence) or isinstance(raw_point, (str, bytes)):
                continue
            if len(raw_point) < 2:
                continue
            try:
                x = float(raw_point[0])
                y = float(raw_point[1])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(x) or not math.isfinite(y):
                continue
            if not 0.0 <= x <= 1.0 or not 0.0 <= y <= 1.0:
                continue
            model_point = (x * canvas_width, y * canvas_height)
            if last is not None and math.dist(last, model_point) < 0.5:
                continue
            points.append([round(model_point[0], 3), round(model_point[1], 3)])
            last = model_point
        return points


_default_registry: Optional[PresetRegistry] = None


def get_registry() -> PresetRegistry:
    global _default_registry
    if _default_registry is None:
        _default_registry = PresetRegistry()
    return _default_registry
