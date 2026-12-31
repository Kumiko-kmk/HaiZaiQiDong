"""Import SVG line art into mouse-sketch-drawer preset JSON."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable, Iterator, List, Sequence, Tuple

from core.curves.flatten import flatten_stroke
from core.curves.segments import segment_from_dict
from core.geometry import FLATNESS_PX
from presets.models import MAX_CANVAS_POINTS, MAX_CANVAS_STROKES
from presets.svg_centerline import FilledShape, filled_shapes_to_centerlines

Point = Tuple[float, float]
StrokePoints = List[Point]
SegmentDict = dict
Affine = Tuple[float, float, float, float, float, float]
IDENTITY: Affine = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_SEPARATOR_RE = re.compile(r"[\s,]*")
_TRANSFORM_RE = re.compile(r"([A-Za-z]+)\s*\(([^)]*)\)")
BRIDGE_GAP_FACTOR = 1.0
MIN_BRIDGE_GAP = 0.5
_EPS = 1e-6


@dataclass
class _StrokeRaw:
    segments: List[SegmentDict]
    closed: bool


@dataclass
class _ParseContext:
    bridge_gap: float
    strokes: List[_StrokeRaw]
    open_stroke: _StrokeRaw | None = None


def _finite_number(raw: str | float) -> float:
    value = float(raw)
    if not math.isfinite(value) or abs(value) > 1e9:
        raise ValueError("SVG 坐标无效或超出范围。")
    return value


def _svg_root(svg_text: str) -> ET.Element:
    if "<!ENTITY" in svg_text:
        raise ValueError("不支持包含自定义实体的 SVG。")
    root = ET.fromstring(svg_text)
    if root.tag.rsplit("}", 1)[-1] != "svg":
        raise ValueError("请选择有效的 SVG 文件。")
    return root


def _prepare_geometry(root: ET.Element) -> None:
    """Discard non-rendering subtrees before both contour and centerline passes."""
    remaining = MAX_CANVAS_POINTS

    def include(element: ET.Element, depth: int) -> bool:
        nonlocal remaining
        tag = element.tag.rsplit("}", 1)[-1]
        if tag in {"defs", "symbol", "clipPath", "mask", "pattern", "marker", "metadata", "foreignObject"}:
            return False
        style, _ = _resolve_element_style(element, {}, False)
        if (style.get("display", "").lower() == "none"
                or style.get("visibility", "").lower() in {"hidden", "collapse"}
                or _style_number(style.get("opacity"), 1) <= 0):
            return False
        if depth > 64:
            raise ValueError("SVG 分组层级过深。")
        if tag == "path":
            current = start = (0.0, 0.0)
            for cmd, args in _path_commands(element.get("d", "")):
                end = start if cmd in "Zz" else _endpoint(cmd, args, current)
                if cmd in "Mm":
                    start = end
                if cmd in "Aa":
                    remaining -= len(_arc_points(current, end, args))
                else:
                    remaining -= max(1, len(args) // 2)
                current = end
                if remaining < 0:
                    break
        elif tag in {"polygon", "polyline"}:
            remaining -= len(_parse_points_attr(element.get("points", "")))
        elif tag in {"circle", "ellipse"}:
            remaining -= 65
        elif tag in {"rect", "line"}:
            remaining -= 5
        if remaining < 0:
            raise ValueError("SVG 路径过于复杂，请适当简化后重试。")
        element[:] = [child for child in element if include(child, depth + 1)]
        return True

    if not include(root, 0):
        raise ValueError("SVG contains no drawable strokes")


def svg_title(svg_text: str) -> str | None:
    try:
        root = _svg_root(svg_text)
    except ET.ParseError:
        return None
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "title":
            text = (element.text or "").strip()
            if text:
                return text
    return None


def svg_to_stroke_dicts(
    svg_text: str,
    *,
    target_half_extent: float = 60.0,
    bridge_gap_factor: float = BRIDGE_GAP_FACTOR,
) -> List[dict]:
    """Extract and normalize SVG contours without preset metadata."""
    root = _svg_root(svg_text)
    _prepare_geometry(root)
    centerlines = _extract_filled_centerlines(root)
    if not centerlines:
        strokes_raw = _extract_contours(root, bridge_gap_factor)
    else:
        strokes_raw = [
            _StrokeRaw(segments=_points_to_polyline_segment(points), closed=False)
            for points in centerlines
            if points
        ]
    if not strokes_raw:
        raise ValueError("SVG contains no drawable strokes")

    valid = [stroke for stroke in strokes_raw if _is_valid_stroke(stroke.segments)]
    if not valid:
        raise ValueError("SVG contains no valid strokes")

    if len(valid) > MAX_CANVAS_STROKES:
        raise ValueError(f"SVG 轮廓数量过多，不能超过 {MAX_CANVAS_STROKES} 笔。")
    segment_groups = [stroke.segments for stroke in valid]
    normalized = _normalize_segment_strokes(segment_groups, target_half_extent=target_half_extent)

    strokes: List[dict] = []
    for segments in normalized:
        if not _is_valid_stroke(segments):
            continue
        strokes.append({"segments": [_round_segment_dict(seg) for seg in segments]})

    if not strokes:
        raise ValueError("SVG contains no valid strokes after normalization")

    return strokes


def extract_svg_strokes(
    svg_text: str,
    *,
    bridge_gap_factor: float = BRIDGE_GAP_FACTOR,
) -> List[_StrokeRaw]:
    root = _svg_root(svg_text)
    _prepare_geometry(root)
    return _extract_contours(root, bridge_gap_factor)


def _extract_contours(root: ET.Element, bridge_gap_factor: float) -> List[_StrokeRaw]:
    bridge_gap = _resolve_bridge_gap(root, bridge_gap_factor=bridge_gap_factor)
    context = _ParseContext(bridge_gap=bridge_gap, strokes=[])
    _walk_svg_element(root, IDENTITY, context)
    _flush_open_stroke(context)
    return context.strokes


def _extract_filled_centerlines(root: ET.Element) -> list[StrokePoints] | None:
    """Return centerlines only when the SVG clearly stores paths as filled silhouettes."""
    shapes: list[FilledShape] = []
    eligible = True
    found_filled_path = False
    point_count = 0

    initial_style = {
        "fill": "black",
        "stroke": "none",
        "fill-rule": "nonzero",
        "display": "inline",
        "visibility": "visible",
        "opacity": "1",
        "fill-opacity": "1",
        "stroke-opacity": "1",
    }

    def walk(
        element: ET.Element,
        parent_matrix: Affine,
        inherited_style: dict[str, str],
        inherited_fill_explicit: bool,
    ) -> None:
        nonlocal eligible, found_filled_path, point_count
        if not eligible:
            return
        matrix = _compose_affine(parent_matrix, _parse_transform_matrix(element.get("transform")))
        style, fill_explicit = _resolve_element_style(
            element,
            inherited_style,
            inherited_fill_explicit,
        )
        if style["display"].strip().lower() == "none":
            return
        if style["visibility"].strip().lower() in {"hidden", "collapse"}:
            return
        if _style_number(style.get("opacity"), 1.0) <= 0:
            return

        tag = element.tag.rsplit("}", 1)[-1]
        if tag in {"line", "polyline"}:
            if _element_has_geometry(element, tag):
                eligible = False
                return
        elif tag in {"path", "polygon", "rect", "circle", "ellipse"} and _element_has_geometry(element, tag):
            visible_fill = _paint_is_visible(style["fill"]) and _style_number(
                style.get("fill-opacity"),
                1.0,
            ) > 0
            visible_stroke = _paint_is_visible(style["stroke"]) and _style_number(
                style.get("stroke-opacity"),
                1.0,
            ) > 0
            if visible_stroke or not visible_fill or not fill_explicit:
                eligible = False
                return
            polygons = _filled_element_polygons(element, tag, matrix)
            point_count += sum(len(points) for points in polygons)
            if point_count > MAX_CANVAS_POINTS:
                raise ValueError("SVG 填充轮廓过于复杂，请简化图案。")
            if not polygons:
                eligible = False
                return
            if tag == "path":
                found_filled_path = True
            fill_rule = style.get("fill-rule", "nonzero").strip().lower()
            shapes.append((polygons, "evenodd" if fill_rule == "evenodd" else "nonzero"))

        for child in element:
            walk(child, matrix, style, fill_explicit)

    walk(root, IDENTITY, initial_style, False)
    if not eligible or not found_filled_path or not shapes:
        return None
    return filled_shapes_to_centerlines(shapes)


def _resolve_element_style(
    element: ET.Element,
    inherited: dict[str, str],
    inherited_fill_explicit: bool,
) -> tuple[dict[str, str], bool]:
    style = dict(inherited)
    fill_explicit = inherited_fill_explicit
    names = {
        "fill",
        "stroke",
        "fill-rule",
        "display",
        "visibility",
        "opacity",
        "fill-opacity",
        "stroke-opacity",
    }
    for name in names:
        raw = element.get(name)
        if raw is not None:
            style[name] = raw
            if name == "fill":
                fill_explicit = True
    inline: dict[str, str] = {}
    for declaration in (element.get("style") or "").split(";"):
        if ":" not in declaration:
            continue
        name, value = declaration.split(":", 1)
        inline[name.strip().lower()] = value.strip()
    for name in names:
        if name in inline:
            style[name] = inline[name]
            if name == "fill":
                fill_explicit = True
    return style, fill_explicit


def _style_number(raw: str | None, fallback: float) -> float:
    try:
        return float(raw) if raw is not None else fallback
    except ValueError:
        return fallback


def _paint_is_visible(raw: str | None) -> bool:
    value = (raw or "").strip().lower().replace(" ", "")
    return value not in {"", "none", "transparent", "rgba(0,0,0,0)"}


def _element_has_geometry(element: ET.Element, tag: str) -> bool:
    if tag == "path":
        return bool((element.get("d") or "").strip())
    if tag in {"line", "polyline", "polygon"}:
        return bool((element.get("points") or "").strip()) if tag != "line" else True
    if tag == "rect":
        return _style_number(element.get("width"), 0) > 0 and _style_number(element.get("height"), 0) > 0
    if tag == "circle":
        return _style_number(element.get("r"), 0) > 0
    if tag == "ellipse":
        return _style_number(element.get("rx"), 0) > 0 and _style_number(element.get("ry"), 0) > 0
    return False


def _filled_element_polygons(
    element: ET.Element,
    tag: str,
    matrix: Affine,
) -> list[StrokePoints]:
    polygons: list[StrokePoints] = []
    if tag == "path":
        for subpath in _parse_path_segments(element.get("d", ""), bridge_gap=0.0):
            if not subpath.closed:
                return []
            transformed = _apply_affine_to_segments(subpath.segments, matrix)
            points = _flatten_raw_segments(transformed)
            if len(points) >= 3:
                polygons.append(points)
        return polygons
    if tag == "polygon":
        points = _apply_affine(_parse_points_attr(element.get("points", "")), matrix)
        return [points] if len(points) >= 3 else []
    if tag == "rect":
        x = _style_number(element.get("x"), 0)
        y = _style_number(element.get("y"), 0)
        width = _style_number(element.get("width"), 0)
        height = _style_number(element.get("height"), 0)
        return [_apply_affine(
            [(x, y), (x + width, y), (x + width, y + height), (x, y + height)],
            matrix,
        )]
    if tag == "circle":
        points = _circle_points(
            _style_number(element.get("cx"), 0),
            _style_number(element.get("cy"), 0),
            _style_number(element.get("r"), 0),
            segments=64,
        )
        return [_apply_affine(points, matrix)]
    if tag == "ellipse":
        points = _ellipse_points(
            _style_number(element.get("cx"), 0),
            _style_number(element.get("cy"), 0),
            _style_number(element.get("rx"), 0),
            _style_number(element.get("ry"), 0),
            segments=64,
        )
        return [_apply_affine(points, matrix)]
    return []


def _flatten_raw_segments(segments: Sequence[SegmentDict]) -> StrokePoints:
    typed = [segment_from_dict(segment) for segment in segments]
    controls = [point for segment in segments for point in _segment_control_points(segment)]
    # Rasterization needs the shape of each curve, but no intermediate points
    # along straight edges. Base precision on the drawing, not SVG user units.
    tolerance = max(max(_bbox_size(controls)) / 1024, 1e-9)
    return flatten_stroke(typed, flatness_px=tolerance, max_step_px=math.inf)


def _walk_svg_element(
    element: ET.Element,
    parent_matrix: Affine,
    context: _ParseContext,
    *,
    inherited_stroke_width: float | None = None,
) -> None:
    matrix = _compose_affine(parent_matrix, _parse_transform_matrix(element.get("transform")))
    raw_stroke_width = element.get("stroke-width")
    stroke_width = inherited_stroke_width
    if raw_stroke_width is not None:
        try:
            stroke_width = float(raw_stroke_width)
        except ValueError:
            pass

    tag = element.tag.rsplit("}", 1)[-1]
    if tag == "path":
        d = element.get("d", "")
        scale = _affine_scale_factor(matrix)
        local_bridge_gap = context.bridge_gap / max(scale, _EPS)
        for subpath in _parse_path_segments(d, bridge_gap=local_bridge_gap):
            segments = _apply_affine_to_segments(subpath.segments, matrix)
            _ingest_stroke(context, _StrokeRaw(segments=segments, closed=subpath.closed))
    elif tag == "line":
        x1 = _finite_number(element.get("x1", 0))
        y1 = _finite_number(element.get("y1", 0))
        x2 = _finite_number(element.get("x2", 0))
        y2 = _finite_number(element.get("y2", 0))
        points = _apply_affine([(x1, y1), (x2, y2)], matrix)
        segments = _points_to_line_segments(points)
        _ingest_stroke(context, _StrokeRaw(segments=segments, closed=False))
    elif tag == "polyline":
        raw = _parse_points_attr(element.get("points", ""))
        points = _apply_affine(raw, matrix)
        segments = _points_to_line_segments(points)
        _ingest_stroke(context, _StrokeRaw(segments=segments, closed=False))
    elif tag == "polygon":
        raw = _parse_points_attr(element.get("points", ""))
        points = _apply_affine(raw, matrix)
        segments = _points_to_line_segments(points, closed=True)
        _ingest_stroke(context, _StrokeRaw(segments=segments, closed=True))
    elif tag == "circle":
        cx = _finite_number(element.get("cx", 0))
        cy = _finite_number(element.get("cy", 0))
        r = _finite_number(element.get("r", 0))
        if r > 0:
            points = _apply_affine(_circle_points(cx, cy, r), matrix)
            segments = _points_to_polyline_segment(points)
            _ingest_stroke(context, _StrokeRaw(segments=segments, closed=True))
    elif tag == "ellipse":
        cx = _finite_number(element.get("cx", 0))
        cy = _finite_number(element.get("cy", 0))
        rx = _finite_number(element.get("rx", 0))
        ry = _finite_number(element.get("ry", 0))
        if rx > 0 and ry > 0:
            points = _apply_affine(_ellipse_points(cx, cy, rx, ry), matrix)
            segments = _points_to_polyline_segment(points)
            _ingest_stroke(context, _StrokeRaw(segments=segments, closed=True))
    elif tag == "rect":
        x = _finite_number(element.get("x", 0))
        y = _finite_number(element.get("y", 0))
        w = _finite_number(element.get("width", 0))
        h = _finite_number(element.get("height", 0))
        if w > 0 and h > 0:
            points = _apply_affine(
                [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)],
                matrix,
            )
            segments = _points_to_polyline_segment(points)
            _ingest_stroke(context, _StrokeRaw(segments=segments, closed=True))

    for child in element:
        _walk_svg_element(child, matrix, context, inherited_stroke_width=stroke_width)

    if tag == "g":
        _flush_open_stroke(context)


def _is_valid_stroke(segments: Sequence[SegmentDict]) -> bool:
    if not segments:
        return False
    return any(seg.get("type") != "move" for seg in segments)


def _distance(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _stroke_endpoints(segments: Sequence[SegmentDict]) -> Tuple[Point, Point]:
    first, last = segments[0], segments[-1]
    start = first["points"][0] if first["type"] == "polyline" else first["to"]
    end = last["points"][-1] if last["type"] == "polyline" else last["to"]
    return tuple(start), tuple(end)


def _flush_open_stroke(context: _ParseContext) -> None:
    if context.open_stroke is not None and _is_valid_stroke(context.open_stroke.segments):
        context.strokes.append(context.open_stroke)
    context.open_stroke = None


def _bridge_segments(
    left: List[SegmentDict],
    right: Sequence[SegmentDict],
    *,
    bridge_gap: float,
) -> List[SegmentDict] | None:
    if not left or not right:
        return None
    _, end_left = _stroke_endpoints(left)
    start_right, _ = _stroke_endpoints(right)
    gap = _distance(end_left, start_right)
    if gap > bridge_gap:
        return None
    if gap > _EPS:
        left.append({"type": "line", "to": list(start_right)})
    left.extend(right[1:] if right[0].get("type") == "move" else right)
    return left


def _ingest_stroke(context: _ParseContext, stroke: _StrokeRaw) -> None:
    if not _is_valid_stroke(stroke.segments):
        return

    if context.open_stroke is None:
        if stroke.closed:
            context.strokes.append(stroke)
            return
        context.open_stroke = stroke
        return

    if stroke.closed:
        _flush_open_stroke(context)
        context.strokes.append(stroke)
        return

    if context.open_stroke.closed:
        _flush_open_stroke(context)
        context.open_stroke = stroke
        return

    merged = _bridge_segments(
        context.open_stroke.segments,
        stroke.segments,
        bridge_gap=context.bridge_gap,
    )
    if merged is not None:
        context.open_stroke = _StrokeRaw(segments=merged, closed=False)
        return

    _flush_open_stroke(context)
    context.open_stroke = stroke


def _affine_scale_factor(matrix: Affine) -> float:
    a, b, c, d, _, _ = matrix
    return (math.hypot(a, b) + math.hypot(c, d)) / 2.0


def _path_commands(d: str) -> Iterator[tuple[str, list[float]]]:
    """Read one complete command at a time, including implicit repetitions."""
    arity = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
    pos = 0
    command = ""
    while True:
        pos = _SEPARATOR_RE.match(d, pos).end()
        if pos == len(d):
            return
        if d[pos].isalpha():
            if not command and d[pos] not in "Mm":
                raise ValueError("SVG 路径必须以 M 或 m 开始。")
            command = d[pos]
            pos += 1
        elif not command or command in "Zz":
            raise ValueError("SVG 路径缺少命令。")
        upper = command.upper()
        if upper not in arity:
            raise ValueError(f"不支持的 SVG 路径命令：{command}")
        values = []
        for index in range(arity[upper]):
            pos = _SEPARATOR_RE.match(d, pos).end()
            if upper == "A" and index in (3, 4):
                # SVG permits adjacent flags without a separating space.
                if pos >= len(d) or d[pos] not in "01":
                    raise ValueError("SVG 圆弧的方向标志必须为 0 或 1。")
                values.append(float(d[pos]))
                pos += 1
            else:
                match = _NUMBER_RE.match(d, pos)
                if match is None:
                    raise ValueError(f"SVG 路径命令 {command} 的参数无效。")
                values.append(_finite_number(match.group()))
                pos = match.end()
        yield command, values
        if upper == "M":
            command = "l" if command == "m" else "L"


def _endpoint(command: str, values: list[float], current: Point) -> Point:
    if command in "Hh":
        return (current[0] + values[0] if command == "h" else values[0], current[1])
    if command in "Vv":
        return (current[0], current[1] + values[0] if command == "v" else values[0])
    x, y = values[-2:]
    return (current[0] + x, current[1] + y) if command.islower() else (x, y)


def _path_measurements(d: str) -> tuple[StrokePoints, List[float]]:
    points: StrokePoints = []
    gaps: List[float] = []
    start = current = (0.0, 0.0)
    has_geometry = False
    for command, values in _path_commands(d):
        if command in "Zz":
            current = start
            continue
        end = _endpoint(command, values, current)
        if command in "Mm":
            if has_geometry:
                gaps.append(_distance(current, end))
            start = end
            has_geometry = False
        else:
            has_geometry = True
        current = end
        points.append(current)
    return points, gaps


def _resolve_bridge_gap(root: ET.Element, *, bridge_gap_factor: float) -> float:
    stroke_widths: List[float] = []
    subpath_gaps: List[float] = []
    bbox_points: List[Point] = []

    def walk(element: ET.Element, matrix: Affine, inherited_stroke_width: float | None) -> None:
        local_matrix = _compose_affine(matrix, _parse_transform_matrix(element.get("transform")))
        scale = _affine_scale_factor(local_matrix)
        stroke_width = inherited_stroke_width
        raw_stroke_width = element.get("stroke-width")
        if raw_stroke_width is not None:
            try:
                stroke_width = float(raw_stroke_width)
            except ValueError:
                pass
        if stroke_width is not None:
            stroke_widths.append(stroke_width * scale)

        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "path":
            d = element.get("d", "")
            points, gaps = _path_measurements(d)
            bbox_points.extend(_apply_affine(points, local_matrix))
            subpath_gaps.extend(gap * scale for gap in gaps)

        for child in element:
            walk(child, local_matrix, stroke_width)

    walk(root, IDENTITY, None)

    if bbox_points:
        width, height = _bbox_size(bbox_points)
        bbox_diag = math.hypot(width, height)
    else:
        bbox_diag = 0.0

    if stroke_widths:
        stroke_width = sum(stroke_widths) / len(stroke_widths)
    elif subpath_gaps:
        positive = sorted(gap for gap in subpath_gaps if gap > _EPS)
        if positive:
            min_gap = positive[0]
            p10 = positive[min(len(positive) - 1, max(1, len(positive) // 10))]
            p25 = positive[len(positive) // 4]
            # Fine voids sit in the low end of the gap distribution, not the median.
            stroke_width = min(p25, max(min_gap * 2.5, p10 * 1.5))
        else:
            stroke_width = 0.0
    else:
        stroke_width = 0.0

    if bbox_diag > 0:
        stroke_width = max(stroke_width, bbox_diag * 0.006)

    return max(stroke_width * bridge_gap_factor, MIN_BRIDGE_GAP)


def _points_to_line_segments(points: StrokePoints, *, closed: bool = False) -> List[SegmentDict]:
    if len(points) < 2:
        return []
    segments: List[SegmentDict] = [{"type": "move", "to": list(points[0])}]
    for point in points[1:]:
        segments.append({"type": "line", "to": list(point)})
    if closed and points[0] != points[-1]:
        segments.append({"type": "line", "to": list(points[0])})
    return segments


def _points_to_polyline_segment(points: StrokePoints) -> List[SegmentDict]:
    if len(points) < 2:
        return []
    return [{"type": "polyline", "points": [list(point) for point in points]}]


def _number_list(raw: str) -> list[float]:
    values = []
    pos = 0
    while True:
        pos = _SEPARATOR_RE.match(raw, pos).end()
        if pos == len(raw):
            return values
        match = _NUMBER_RE.match(raw, pos)
        if not match:
            raise ValueError("SVG 数值格式无效。")
        values.append(_finite_number(match.group()))
        pos = match.end()


def _parse_points_attr(raw: str) -> StrokePoints:
    numbers = _number_list(raw)
    if len(numbers) % 2:
        raise ValueError("SVG 坐标必须成对出现。")
    return list(zip(numbers[::2], numbers[1::2]))


def _circle_points(cx: float, cy: float, radius: float, segments: int = 32) -> StrokePoints:
    return [
        (
            cx + radius * math.cos(2 * math.pi * index / segments),
            cy + radius * math.sin(2 * math.pi * index / segments),
        )
        for index in range(segments + 1)
    ]


def _ellipse_points(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    segments: int = 48,
) -> StrokePoints:
    return [
        (
            cx + rx * math.cos(2 * math.pi * index / segments),
            cy + ry * math.sin(2 * math.pi * index / segments),
        )
        for index in range(segments + 1)
    ]


def _parse_transform_matrix(raw: str | None) -> Affine:
    matrix = IDENTITY
    if not raw:
        return matrix
    end = 0
    for match in _TRANSFORM_RE.finditer(raw):
        if raw[end:match.start()].strip(" ,\t\r\n"):
            raise ValueError("SVG 变换格式无效。")
        kind = match.group(1).lower()
        parts = _number_list(match.group(2))
        if kind == "translate" and len(parts) in (1, 2):
            local = (1.0, 0.0, 0.0, 1.0, parts[0], parts[1] if len(parts) == 2 else 0.0)
        elif kind == "scale" and len(parts) in (1, 2):
            local = (parts[0], 0.0, 0.0, parts[-1], 0.0, 0.0)
        elif kind == "matrix" and len(parts) == 6:
            local = tuple(parts)
        elif kind == "rotate" and len(parts) in (1, 3):
            theta = math.radians(parts[0])
            c, s = math.cos(theta), math.sin(theta)
            x, y = parts[1:] if len(parts) == 3 else (0.0, 0.0)
            local = (c, s, -s, c, x - c * x + s * y, y - s * x - c * y)
        elif kind in {"skewx", "skewy"} and len(parts) == 1:
            tangent = math.tan(math.radians(parts[0]))
            local = (1.0, tangent if kind == "skewy" else 0.0,
                     tangent if kind == "skewx" else 0.0, 1.0, 0.0, 0.0)
        else:
            raise ValueError(f"SVG 变换无效：{kind}")
        matrix = _compose_affine(matrix, local)
        end = match.end()
    if raw[end:].strip(" ,\t\r\n"):
        raise ValueError("SVG 变换格式无效。")
    return matrix


def _compose_affine(outer: Affine, inner: Affine) -> Affine:
    a1, b1, c1, d1, e1, f1 = inner
    a2, b2, c2, d2, e2, f2 = outer
    return (
        a2 * a1 + c2 * b1,
        b2 * a1 + d2 * b1,
        a2 * c1 + c2 * d1,
        b2 * c1 + d2 * d1,
        a2 * e1 + c2 * f1 + e2,
        b2 * e1 + d2 * f1 + f2,
    )


def _apply_affine_point(point: Point, matrix: Affine) -> Point:
    a, b, c, d, e, f = matrix
    x, y = point
    return _finite_number(a * x + c * y + e), _finite_number(b * x + d * y + f)


def _apply_affine(points: Sequence[Point], matrix: Affine) -> StrokePoints:
    return [_apply_affine_point(point, matrix) for point in points]


def _apply_affine_to_segments(segments: Sequence[SegmentDict], matrix: Affine) -> List[SegmentDict]:
    return [_transform_segment_dict(segment, lambda p: _apply_affine_point(p, matrix)) for segment in segments]


def _transform_segment_dict(segment: SegmentDict, transform: Callable[[Point], Point]) -> SegmentDict:
    seg_type = segment["type"]
    if seg_type == "move":
        return {"type": "move", "to": list(transform(tuple(segment["to"])))}
    if seg_type == "line":
        return {"type": "line", "to": list(transform(tuple(segment["to"])))}
    if seg_type == "cubicBezier":
        return {
            "type": "cubicBezier",
            "c1": list(transform(tuple(segment["c1"]))),
            "c2": list(transform(tuple(segment["c2"]))),
            "to": list(transform(tuple(segment["to"]))),
        }
    if seg_type == "quadraticBezier":
        return {
            "type": "quadraticBezier",
            "c": list(transform(tuple(segment["c"]))),
            "to": list(transform(tuple(segment["to"]))),
        }
    if seg_type == "polyline":
        return {
            "type": "polyline",
            "points": [list(transform(tuple(point))) for point in segment["points"]],
        }
    raise ValueError(f"Unsupported segment type for transform: {seg_type!r}")


def _segment_control_points(segment: SegmentDict) -> List[Point]:
    seg_type = segment["type"]
    if seg_type == "move":
        return [tuple(segment["to"])]
    if seg_type == "line":
        return [tuple(segment["to"])]
    if seg_type == "cubicBezier":
        return [tuple(segment["c1"]), tuple(segment["c2"]), tuple(segment["to"])]
    if seg_type == "quadraticBezier":
        return [tuple(segment["c"]), tuple(segment["to"])]
    if seg_type == "polyline":
        return [tuple(point) for point in segment["points"]]
    raise ValueError(f"Unsupported segment type for bbox: {seg_type!r}")


def _parse_path_segments(d: str, *, bridge_gap: float = MIN_BRIDGE_GAP) -> List[_StrokeRaw]:
    subpaths: List[_StrokeRaw] = []
    segments: List[SegmentDict] = []
    current = start = (0.0, 0.0)
    prev_cmd = ""
    prev_control: Point | None = None

    def flush(closed: bool) -> None:
        nonlocal segments
        if _is_valid_stroke(segments):
            subpaths.append(_StrokeRaw(segments=segments, closed=closed))
        segments = []

    def control(x: float, y: float) -> Point:
        return (current[0] + x, current[1] + y) if cmd.islower() else (x, y)

    for cmd, args in _path_commands(d):
        upper = cmd.upper()
        end = start if upper == "Z" else _endpoint(cmd, args, current)
        if upper == "M":
            gap = _distance(current, end)
            if bridge_gap > 0 and gap <= bridge_gap and prev_cmd == "Z" and subpaths:
                segments = subpaths.pop().segments
            if bridge_gap > 0 and gap <= bridge_gap and len(segments) > 1:
                if gap > _EPS:
                    segments.append({"type": "line", "to": list(end)})
            else:
                flush(False)
                segments = [{"type": "move", "to": list(end)}]
            start = end
            prev_control = None
        elif upper == "Z":
            if current != start:
                segments.append({"type": "line", "to": list(start)})
            flush(True)
            prev_control = None
        else:
            if not segments:
                # Continuing a closed subpath starts at its original move point.
                segments = [{"type": "move", "to": list(current)}]
            if upper in {"L", "H", "V"}:
                segments.append({"type": "line", "to": list(end)})
                prev_control = None
            elif upper in {"C", "S"}:
                c1 = current
                if upper == "C":
                    c1 = control(*args[:2])
                elif prev_cmd in {"C", "S"} and prev_control is not None:
                    c1 = _reflect_control(current, prev_control)
                c2 = control(*args[-4:-2])
                segments.append({"type": "cubicBezier", "c1": list(c1), "c2": list(c2), "to": list(end)})
                prev_control = c2
            elif upper in {"Q", "T"}:
                c = current
                if upper == "Q":
                    c = control(*args[:2])
                elif prev_cmd in {"Q", "T"} and prev_control is not None:
                    c = _reflect_control(current, prev_control)
                segments.append({"type": "quadraticBezier", "c": list(c), "to": list(end)})
                prev_control = c
            elif upper == "A":
                arc = _arc_points(current, end, args)
                if len(arc) >= 2:
                    segments.extend(_points_to_polyline_segment(arc))
                prev_control = None
        current = end
        prev_cmd = upper

    flush(False)
    return subpaths


def _reflect_control(current: Point, control: Point) -> Point:
    return (2 * current[0] - control[0], 2 * current[1] - control[1])


def _arc_points(current: Point, end: Point, args: list[float]) -> StrokePoints:
    rx, ry, rotation, large, sweep = args[:5]
    return _flatten_arc(current, end, rx, ry, rotation, int(large), int(sweep), FLATNESS_PX)


def _flatten_arc(
    start: Point,
    end: Point,
    rx: float,
    ry: float,
    rotation_deg: float,
    large_arc: int,
    sweep: int,
    tolerance: float,
) -> StrokePoints:
    if start == end:
        return [start]
    if rx == 0 or ry == 0:
        return [start, end]

    rx = abs(rx)
    ry = abs(ry)
    phi = math.radians(rotation_deg % 360)
    cos_phi = math.cos(phi)
    sin_phi = math.sin(phi)

    dx = (start[0] - end[0]) / 2.0
    dy = (start[1] - end[1]) / 2.0
    x1 = cos_phi * dx + sin_phi * dy
    y1 = -sin_phi * dx + cos_phi * dy

    rx_sq = rx * rx
    ry_sq = ry * ry
    x1_sq = x1 * x1
    y1_sq = y1 * y1
    radii_scale = x1_sq / rx_sq + y1_sq / ry_sq
    if radii_scale > 1:
        scale = math.sqrt(radii_scale)
        rx *= scale
        ry *= scale
        rx_sq = rx * rx
        ry_sq = ry * ry

    numerator = rx_sq * ry_sq - rx_sq * y1_sq - ry_sq * x1_sq
    denominator = rx_sq * y1_sq + ry_sq * x1_sq
    coef = 0.0 if denominator == 0 else math.sqrt(max(0.0, numerator / denominator))
    if large_arc == sweep:
        coef = -coef

    cx1 = coef * ((rx * y1) / ry)
    cy1 = coef * (-(ry * x1) / rx)
    center = (
        cos_phi * cx1 - sin_phi * cy1 + (start[0] + end[0]) / 2.0,
        sin_phi * cx1 + cos_phi * cy1 + (start[1] + end[1]) / 2.0,
    )

    def angle(u: Point, v: Point) -> float:
        dot = u[0] * v[0] + u[1] * v[1]
        det = u[0] * v[1] - u[1] * v[0]
        return math.atan2(det, dot)

    v1 = ((x1 - cx1) / rx, (y1 - cy1) / ry)
    v2 = ((-x1 - cx1) / rx, (-y1 - cy1) / ry)
    theta1 = angle((1.0, 0.0), v1)
    delta = angle(v1, v2)
    if sweep == 0 and delta > 0:
        delta -= 2 * math.pi
    elif sweep == 1 and delta < 0:
        delta += 2 * math.pi

    arc_length = abs(delta) * max(rx, ry)
    segments = min(256, max(4, int(math.ceil(arc_length / max(tolerance, 0.1)))))
    points: StrokePoints = [start]
    for step in range(1, segments + 1):
        t = step / segments
        arc_angle = theta1 + delta * t
        local = (rx * math.cos(arc_angle), ry * math.sin(arc_angle))
        point = (
            cos_phi * local[0] - sin_phi * local[1] + center[0],
            sin_phi * local[0] + cos_phi * local[1] + center[1],
        )
        points.append(point)
    points[-1] = end
    return points


def _round_point(point: Point) -> Point:
    return round(point[0], 2), round(point[1], 2)


def _round_segment_dict(segment: SegmentDict) -> SegmentDict:
    seg_type = segment["type"]
    if seg_type == "move":
        return {"type": "move", "to": list(_round_point(tuple(segment["to"])))}
    if seg_type == "line":
        return {"type": "line", "to": list(_round_point(tuple(segment["to"])))}
    if seg_type == "cubicBezier":
        return {
            "type": "cubicBezier",
            "c1": list(_round_point(tuple(segment["c1"]))),
            "c2": list(_round_point(tuple(segment["c2"]))),
            "to": list(_round_point(tuple(segment["to"]))),
        }
    if seg_type == "quadraticBezier":
        return {
            "type": "quadraticBezier",
            "c": list(_round_point(tuple(segment["c"]))),
            "to": list(_round_point(tuple(segment["to"]))),
        }
    if seg_type == "polyline":
        return {
            "type": "polyline",
            "points": [list(_round_point(tuple(point))) for point in segment["points"]],
        }
    raise ValueError(f"Unsupported segment type for rounding: {seg_type!r}")


def _bbox_center(points: Sequence[Point]) -> Point:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def _bbox_size(points: Sequence[Point]) -> Tuple[float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return max(xs) - min(xs), max(ys) - min(ys)


def _normalize_segment_strokes(
    strokes: Sequence[Sequence[SegmentDict]],
    *,
    target_half_extent: float = 60.0,
) -> List[List[SegmentDict]]:
    all_points = [
        point
        for stroke in strokes
        for segment in stroke
        for point in _segment_control_points(segment)
    ]
    if not all_points:
        return [list(stroke) for stroke in strokes]

    cx, cy = _bbox_center(all_points)

    def center_and_scale(point: Point) -> Point:
        x = point[0] - cx
        y = point[1] - cy
        return x, y

    centered = [
        [_transform_segment_dict(segment, center_and_scale) for segment in stroke]
        for stroke in strokes
    ]
    flat = [
        point
        for stroke in centered
        for segment in stroke
        for point in _segment_control_points(segment)
    ]
    width, height = _bbox_size(flat)
    max_half = max(width, height) / 2.0
    if max_half <= 1e-6:
        return centered

    scale = target_half_extent / max_half

    def apply_scale(point: Point) -> Point:
        return point[0] * scale, point[1] * scale

    return [
        [_transform_segment_dict(segment, apply_scale) for segment in stroke]
        for stroke in centered
    ]
