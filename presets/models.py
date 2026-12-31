"""Data models for sketch presets."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from functools import cached_property
from typing import List, Tuple

from core.curves.bounds import stroke_extrema
from core.curves.flatten import PreviewTooComplex, flatten_stroke
from core.curves.segments import (
    ArcSegment,
    CubicBezierSegment,
    CurveSegment,
    EllipseSegment,
    LineSegment,
    MoveSegment,
    PolylineSegment,
    QuadraticBezierSegment,
    segment_from_dict,
    segment_to_dict,
)
from core.mouse_controller import MouseButton

Point = Tuple[float, float]
MAX_CANVAS_STROKES = 1024
MAX_CANVAS_POINTS = 50_000
_MAX_PATH_LENGTH = 1_000_000
_RESERVED_ID = re.compile(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]", re.IGNORECASE)


def valid_preset_id(value: object) -> bool:
    """Identifiers become Windows filenames for presets and their thumbnails."""
    return (
        isinstance(value, str)
        and re.fullmatch(r"[\w-][\w .-]{0,95}", value) is not None
        and not value.endswith((".", " "))
        and not _RESERVED_ID.fullmatch(value.split(".")[0].rstrip())
    )


def _checked_text(value: object) -> str:
    text = str(value).strip()
    text.encode("utf-8")  # reject unpaired surrogates before storage or display
    return text


def _geometry_cost(stroke: Stroke) -> tuple[int, float]:
    """Bound both source size and the work needed to flatten imported paths."""
    count = 0
    length = 0.0
    pen = None
    for segment in stroke.segments:
        if isinstance(segment, (ArcSegment, EllipseSegment)):
            radii = (segment.radius,) if isinstance(segment, ArcSegment) else (segment.rx, segment.ry)
            if any(not math.isfinite(r) or r <= 0 for r in radii):
                raise ValueError("圆弧或椭圆的半径无效。")
            if isinstance(segment, EllipseSegment) and not math.isfinite(segment.rotation):
                raise ValueError("椭圆角度无效。")
            if not abs(segment.end_angle - segment.start_angle) <= 360:
                raise ValueError("圆弧或椭圆的起止角度无效。")
            length += math.tau * max(radii)
            vertices = (segment.center,)
        elif isinstance(segment, PolylineSegment):
            vertices = segment.points
        elif isinstance(segment, MoveSegment):
            vertices = (segment.to,)
        else:
            if pen is None:
                raise ValueError("直线或贝塞尔曲线缺少起点，请先添加 move。")
            if isinstance(segment, CubicBezierSegment):
                vertices = (segment.c1, segment.c2, segment.to)
            elif isinstance(segment, QuadraticBezierSegment):
                vertices = (segment.c, segment.to)
            else:
                vertices = (segment.to,)
        count += len(vertices)
        for point in vertices:
            if not all(math.isfinite(c) and abs(c) <= _MAX_PATH_LENGTH for c in point):
                raise ValueError("笔画坐标无效或范围过大。")
            if pen is not None:
                length += math.dist(pen, point)
            pen = point
    return count, length


@dataclass(frozen=True)
class Stroke:
    segments: Tuple[CurveSegment, ...]

    @property
    def points(self) -> List[Point]:
        """Compatibility: approximate polyline vertices from segments."""
        vertices: List[Point] = []
        pen: Point | None = None
        for segment in self.segments:
            if isinstance(segment, MoveSegment):
                if pen is None:
                    vertices.append(segment.to)
                elif vertices[-1] != segment.to:
                    vertices.append(segment.to)
                pen = segment.to
            elif isinstance(segment, LineSegment):
                if not vertices or vertices[-1] != segment.to:
                    vertices.append(segment.to)
                pen = segment.to
            elif isinstance(segment, PolylineSegment):
                for point in segment.points:
                    if not vertices or vertices[-1] != point:
                        vertices.append(point)
                if segment.points:
                    pen = segment.points[-1]
            elif isinstance(segment, (ArcSegment, EllipseSegment)):
                if not vertices:
                    vertices.append(segment.center)
                pen = segment.center
            elif isinstance(segment, (CubicBezierSegment, QuadraticBezierSegment)):
                if not vertices or vertices[-1] != segment.to:
                    vertices.append(segment.to)
                pen = segment.to
        return vertices

    def to_dict(self) -> dict:
        return {"segments": [segment_to_dict(segment) for segment in self.segments]}

    @classmethod
    def from_dict(cls, data: dict) -> Stroke:
        if not isinstance(data, dict):
            raise ValueError("笔画必须是对象。")
        if "segments" in data:
            raw_segments = data.get("segments", [])
            if not isinstance(raw_segments, list) or not raw_segments:
                raise ValueError("Stroke segments must be a non-empty list")
            if not all(isinstance(item, dict) for item in raw_segments):
                raise ValueError("线段必须是对象。")
            segments = tuple(segment_from_dict(item) for item in raw_segments)
            return cls(segments=segments)

        raw_points = data.get("points", [])
        if not isinstance(raw_points, list) or not raw_points:
            raise ValueError("Stroke must contain segments or points")
        points: List[Point] = []
        for item in raw_points:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                raise ValueError("笔画坐标必须是 [x, y]。")
            points.append((float(item[0]), float(item[1])))
        if not points:
            raise ValueError("Stroke must contain at least one point")
        return cls(segments=(PolylineSegment(points=tuple(points)),))


def preview_paths(strokes: list[Stroke], flatness: float) -> list[list[Point]]:
    """Limit tessellated points across the entire drawing, including repeated arcs."""
    remaining = MAX_CANVAS_POINTS
    paths = []
    for stroke in strokes:
        if remaining <= 0:
            raise PreviewTooComplex()
        path = flatten_stroke(stroke.segments, flatness, max_step_px=math.inf, point_limit=remaining)
        remaining -= len(path)
        paths.append(path)
    return paths


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    version: int
    strokes: List[Stroke]
    description: str = ""
    tags: Tuple[str, ...] = ()
    menu_order: int | None = None
    draw_button: MouseButton = MouseButton.RIGHT

    @cached_property
    def drawing_key(self) -> str:
        """Keep the same thumbnail when renaming, but never after changing strokes."""
        drawing = [self.id, [stroke.to_dict() for stroke in self.strokes]]
        return hashlib.sha256(json.dumps(drawing, separators=(",", ":")).encode()).hexdigest()

    @classmethod
    def from_dict(cls, data: dict) -> Preset:
        preset_id = data.get("id")
        if not valid_preset_id(preset_id):
            raise ValueError("预设 id 无效，请使用字母、汉字、数字、下划线或短横线。")
        name = _checked_text(data.get("name", preset_id))
        if not name:
            raise ValueError("Preset name is required")

        raw_strokes = data.get("strokes", [])
        if not isinstance(raw_strokes, list) or not raw_strokes:
            raise ValueError("Preset must contain at least one stroke")

        strokes = []
        point_count = 0
        path_length = 0.0
        for raw in raw_strokes:
            segments = Stroke.from_dict(raw).segments
            # A move inside a stroke means lift the pen, not draw a connector.
            starts = [0] + [i for i, part in enumerate(segments) if i and isinstance(part, MoveSegment)]
            for start, end in zip(starts, starts[1:] + [len(segments)]):
                stroke = Stroke(segments[start:end])
                count, length = _geometry_cost(stroke)
                point_count += count
                path_length += length
                strokes.append(stroke)
                if (len(strokes) > MAX_CANVAS_STROKES or point_count > MAX_CANVAS_POINTS
                        or path_length > _MAX_PATH_LENGTH):
                    raise ValueError("预设过于复杂，请简化笔画或缩小坐标范围。")
        if any(isinstance(seg, (ArcSegment, EllipseSegment, QuadraticBezierSegment, CubicBezierSegment))
               for stroke in strokes for seg in stroke.segments):
            # Validate at a standard display size, independent of the units in
            # the file. The overlay also checks its actual maximum zoom.
            extent = max(max(abs(x), abs(y)) for s in strokes for x, y in stroke_extrema(s.segments))
            preview_paths(strokes, max(extent / 1024, 1e-12))
        version = int(data.get("version", 1))
        description = _checked_text(data.get("description", ""))

        raw_tags = data.get("tags", [])
        tags: Tuple[str, ...] = tuple(
            _checked_text(tag) for tag in raw_tags if str(tag).strip()
        ) if isinstance(raw_tags, list) else ()

        raw_menu_order = data.get("menuOrder")
        menu_order = int(raw_menu_order) if raw_menu_order is not None else None

        button_raw = str(data.get("drawButton", "right")).strip().lower()
        draw_button = MouseButton.RIGHT if button_raw == "right" else MouseButton.LEFT

        return cls(
            id=preset_id,
            name=name,
            version=version,
            strokes=strokes,
            description=description,
            tags=tags,
            menu_order=menu_order,
            draw_button=draw_button,
        )
