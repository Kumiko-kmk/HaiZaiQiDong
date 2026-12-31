"""Pure-Python centerline extraction for SVG artwork stored as filled silhouettes."""

from __future__ import annotations

import math
from typing import Sequence

Point = tuple[float, float]
Polygon = Sequence[Point]
FilledShape = tuple[Sequence[Polygon], str]

RASTER_MAX_EXTENT = 560
RASTER_PADDING = 3
_NEIGHBOR_OFFSETS = (
    (0, -1),
    (1, -1),
    (1, 0),
    (1, 1),
    (0, 1),
    (-1, 1),
    (-1, 0),
    (-1, -1),
)


def filled_shapes_to_centerlines(shapes: Sequence[FilledShape]) -> list[list[Point]]:
    """Rasterize filled vector shapes, thin them, and return editable centerline polylines."""
    points = [point for polygons, _fill_rule in shapes for polygon in polygons for point in polygon]
    if not points:
        return []

    min_x = min(point[0] for point in points)
    max_x = max(point[0] for point in points)
    min_y = min(point[1] for point in points)
    max_y = max(point[1] for point in points)
    width = max(max_x - min_x, 1e-6)
    height = max(max_y - min_y, 1e-6)
    scale = (RASTER_MAX_EXTENT - RASTER_PADDING * 2) / max(width, height)
    raster_width = max(1, int(math.ceil(width * scale)) + RASTER_PADDING * 2)
    raster_height = max(1, int(math.ceil(height * scale)) + RASTER_PADDING * 2)

    def to_raster(point: Point) -> Point:
        return (
            (point[0] - min_x) * scale + RASTER_PADDING,
            (point[1] - min_y) * scale + RASTER_PADDING,
        )

    raster_shapes: list[FilledShape] = [
        (
            [[to_raster(point) for point in polygon] for polygon in polygons],
            fill_rule,
        )
        for polygons, fill_rule in shapes
    ]
    filled = _rasterize_shapes(raster_shapes, raster_width, raster_height)
    if not any(filled):
        return []

    skeleton = _thin_zhang_suen(filled)
    pixel_strokes = _trace_skeleton(skeleton)
    pixel_strokes.extend(_untraced_dots(filled, pixel_strokes))

    def from_raster(point: Point) -> Point:
        return (
            (point[0] - RASTER_PADDING) / scale + min_x,
            (point[1] - RASTER_PADDING) / scale + min_y,
        )

    strokes: list[list[Point]] = []
    for stroke in pixel_strokes:
        simplified = _simplify_polyline(stroke, epsilon=0.72)
        if not simplified:
            continue
        strokes.append([from_raster(point) for point in simplified])
    return strokes


def _untraced_dots(filled: Sequence[int], strokes: Sequence[Sequence[Point]]) -> list[list[Point]]:
    """Preserve isolated filled components that thin to an empty 2x2 block."""
    # Flood from one point per chain, covering the original ink connected to
    # that chain. What remains has no representation at all in the drawing.
    remaining = [0, *filled, 0]

    def consume(y: int, seed: int) -> Point:
        pending = [(y, seed)]
        top = bottom = y
        left = right = seed.bit_length() - 1
        while pending:
            row, bits = pending.pop()
            span = remaining[row] & bits
            if not span:
                continue
            # Fill the horizontal run, then visit both adjacent rows with
            # the same eight-neighbor connectivity as the skeleton tracer.
            while True:
                adjacent = span | (span >> 1) | (span << 1)
                expanded = adjacent & remaining[row]
                if expanded == span:
                    break
                span = expanded
            remaining[row] ^= span
            left = min(left, (span & -span).bit_length() - 1)
            right = max(right, span.bit_length() - 1)
            top, bottom = min(top, row), max(bottom, row)
            for other in (row - 1, row + 1):
                if adjacent & remaining[other]:
                    pending.append((other, adjacent))
        return (left + right + 1) / 2, (top + bottom - 1) / 2

    for stroke in strokes:
        x, y = stroke[0]
        if remaining[int(y) + 1] & (1 << int(x)):
            consume(int(y) + 1, 1 << int(x))
    dots = []
    for y in range(1, len(remaining) - 1):
        while remaining[y]:
            dots.append([consume(y, remaining[y] & -remaining[y])])
    return dots


def _rasterize_shapes(
    shapes: Sequence[FilledShape],
    width: int,
    height: int,
) -> list[int]:
    """One integer per scanline. A range of filled pixels is a single bitwise OR."""
    rows = [0] * height
    # Cap work on paths that repeatedly cross the entire raster. The source
    # coordinate count alone does not bound the number of scanline crossings.
    crossings_left = 2_000_000
    seen = set()
    for polygons, fill_rule in shapes:
        outline = tuple(tuple(polygon) for polygon in polygons if len(polygon) >= 3)
        if not outline or (outline, fill_rule) in seen:
            continue
        seen.add((outline, fill_rule))
        # Only traverse a non-horizontal edge on rows where it intersects
        # a pixel center. Keep the half-open y interval used by both fill rules.
        starts: dict[int, list[tuple[int, Point, Point]]] = {}
        bottom = 0
        for polygon in outline:
            for a, b in zip(polygon, polygon[1:] + polygon[:1]):
                if abs(b[1] - a[1]) < 1e-12:
                    continue
                start = max(0, math.ceil(min(a[1], b[1]) - 0.5))
                stop = min(height, math.ceil(max(a[1], b[1]) - 0.5))
                if stop <= start:
                    continue
                crossings_left -= stop - start
                if crossings_left < 0:
                    raise ValueError("SVG 填充轮廓交叉过多，请合并重复图层或简化路径。")
                starts.setdefault(start, []).append((stop, a, b))
                bottom = max(bottom, stop)
        if not starts:
            continue
        active = []
        for y in range(min(starts), bottom):
            active = [edge for edge in active if edge[0] > y]
            active.extend(starts.get(y, ()))
            events = []
            for _, a, b in active:
                amount = (y + 0.5 - a[1]) / (b[1] - a[1])
                x = a[0] + (b[0] - a[0]) * amount
                events.append((x, 1 if b[1] > a[1] else -1))
            events.sort(key=lambda event: event[0])
            intervals = (
                _evenodd_intervals(events)
                if fill_rule == "evenodd"
                else _nonzero_intervals(events)
            )
            for left, right in intervals:
                first = max(0, math.ceil(left - 0.5))
                last = min(width - 1, math.floor(right - 0.5))
                if first <= last:
                    rows[y] |= ((1 << (last - first + 1)) - 1) << first
    return rows


def _evenodd_intervals(events: Sequence[tuple[float, int]]) -> list[tuple[float, float]]:
    xs = [event[0] for event in events]
    return [
        (xs[index], xs[index + 1])
        for index in range(0, len(xs) - 1, 2)
        if xs[index + 1] > xs[index]
    ]


def _nonzero_intervals(events: Sequence[tuple[float, int]]) -> list[tuple[float, float]]:
    intervals: list[tuple[float, float]] = []
    winding = 0
    start_x: float | None = None
    index = 0
    while index < len(events):
        x = events[index][0]
        delta = 0
        while index < len(events) and abs(events[index][0] - x) < 1e-9:
            delta += events[index][1]
            index += 1
        was_inside = winding != 0
        winding += delta
        is_inside = winding != 0
        if not was_inside and is_inside:
            start_x = x
        elif was_inside and not is_inside and start_x is not None and x > start_x:
            intervals.append((start_x, x))
            start_x = None
    return intervals


def _removable_pixels(north: int, row: int, south: int, phase: int) -> int:
    """Apply the Zhang-Suen conditions to all pixels in a row simultaneously."""
    east, west = row >> 1, row << 1
    if phase == 0:
        candidates = row & ~(east & south & (north | west))
    else:
        candidates = row & ~(north & west & (east | south))
    if not candidates:
        return 0

    # Exactly one 0 -> 1 transition around the eight neighbors means that
    # all occupied neighbors are consecutive. In that case the count lies
    # in [2, 6] iff there is both an occupied pair and an empty pair.
    seen = filled_pair = empty_pair = 0
    prev = north << 1
    for curr in (north, north >> 1, east, south >> 1, south, south << 1, west, north << 1):
        rising = curr & ~prev
        candidates &= ~(seen & rising)
        seen |= rising
        filled_pair |= prev & curr
        empty_pair |= ~(prev | curr)
        prev = curr
    return candidates & seen & filled_pair & empty_pair


def _thin_zhang_suen(filled: Sequence[int]) -> set[tuple[int, int]]:
    rows = [0, *filled, 0]
    while True:
        changed = False
        for phase in (0, 1):
            previous = rows
            rows = previous.copy()
            for y in range(1, len(previous) - 1):
                if not previous[y]:
                    continue
                remove = _removable_pixels(previous[y - 1], previous[y], previous[y + 1], phase)
                if remove:
                    rows[y] &= ~remove
                    changed = True
        if not changed:
            break
    pixels = set()
    for y, row in enumerate(rows[1:-1]):
        while row:
            bit = row & -row
            pixels.add((bit.bit_length() - 1, y))
            row ^= bit
    return pixels


def _pixel_neighbors(
    pixel: tuple[int, int],
    pixels: set[tuple[int, int]],
) -> list[tuple[int, int]]:
    x, y = pixel
    return [
        (x + offset_x, y + offset_y)
        for offset_x, offset_y in _NEIGHBOR_OFFSETS
        if (x + offset_x, y + offset_y) in pixels
    ]


def _edge_key(
    first: tuple[int, int],
    second: tuple[int, int],
) -> tuple[tuple[int, int], tuple[int, int]]:
    return (first, second) if first <= second else (second, first)


def _trace_skeleton(pixels: set[tuple[int, int]]) -> list[list[Point]]:
    if not pixels:
        return []
    adjacency = {pixel: _pixel_neighbors(pixel, pixels) for pixel in pixels}
    nodes = {pixel for pixel, neighbors in adjacency.items() if len(neighbors) != 2}
    visited: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    strokes: list[list[Point]] = []

    for node in sorted(nodes):
        if not adjacency[node]:
            strokes.append([(node[0] + 0.5, node[1] + 0.5)])
            continue
        for neighbor in adjacency[node]:
            edge = _edge_key(node, neighbor)
            if edge in visited:
                continue
            stroke = _trace_edge_chain(node, neighbor, adjacency, nodes, visited)
            isolated_pair = len(adjacency[node]) == len(adjacency[neighbor]) == 1
            if isolated_pair or _is_meaningful_chain(stroke):
                strokes.append([(x + 0.5, y + 0.5) for x, y in stroke])

    for pixel in sorted(pixels):
        for neighbor in adjacency[pixel]:
            edge = _edge_key(pixel, neighbor)
            if edge in visited:
                continue
            stroke = _trace_edge_chain(pixel, neighbor, adjacency, nodes, visited)
            if _is_meaningful_chain(stroke):
                strokes.append([(x + 0.5, y + 0.5) for x, y in stroke])
    return strokes


def _is_meaningful_chain(stroke: Sequence[tuple[int, int]]) -> bool:
    if len(stroke) < 2:
        return False
    length = sum(
        math.hypot(end[0] - start[0], end[1] - start[1])
        for start, end in zip(stroke, stroke[1:])
    )
    # Adjacent junction pixels form tiny graph edges, not visible drawing branches.
    return length > math.sqrt(2.0) + 1e-6


def _trace_edge_chain(
    start: tuple[int, int],
    neighbor: tuple[int, int],
    adjacency: dict[tuple[int, int], list[tuple[int, int]]],
    nodes: set[tuple[int, int]],
    visited: set[tuple[tuple[int, int], tuple[int, int]]],
) -> list[tuple[int, int]]:
    stroke = [start, neighbor]
    visited.add(_edge_key(start, neighbor))
    previous = start
    current = neighbor
    while current not in nodes:
        candidates = [pixel for pixel in adjacency[current] if pixel != previous]
        if not candidates:
            break
        next_pixel = candidates[0]
        edge = _edge_key(current, next_pixel)
        if edge in visited:
            if next_pixel == start:
                stroke.append(next_pixel)
            break
        visited.add(edge)
        stroke.append(next_pixel)
        previous, current = current, next_pixel
    return stroke


def _simplify_polyline(points: Sequence[Point], epsilon: float) -> list[Point]:
    if len(points) <= 2:
        return list(points)
    closed = len(points) > 3 and points[0] == points[-1]
    source = list(points[:-1] if closed else points)
    if closed:
        source.append(source[0])
    simplified = _rdp(source, epsilon)
    if closed and simplified[0] != simplified[-1]:
        simplified.append(simplified[0])
    return simplified


def _rdp(points: Sequence[Point], epsilon: float) -> list[Point]:
    if len(points) <= 2:
        return list(points)
    start = points[0]
    end = points[-1]
    max_distance = -1.0
    split_index = 0
    for index, point in enumerate(points[1:-1], start=1):
        distance = _point_to_segment_distance(point, start, end)
        if distance > max_distance:
            max_distance = distance
            split_index = index
    if max_distance <= epsilon:
        return [start, end]
    left = _rdp(points[: split_index + 1], epsilon)
    right = _rdp(points[split_index:], epsilon)
    return left[:-1] + right


def _point_to_segment_distance(point: Point, start: Point, end: Point) -> float:
    delta_x = end[0] - start[0]
    delta_y = end[1] - start[1]
    length_squared = delta_x * delta_x + delta_y * delta_y
    if length_squared <= 1e-12:
        return math.hypot(point[0] - start[0], point[1] - start[1])
    amount = max(
        0.0,
        min(
            1.0,
            ((point[0] - start[0]) * delta_x + (point[1] - start[1]) * delta_y)
            / length_squared,
        ),
    )
    nearest_x = start[0] + delta_x * amount
    nearest_y = start[1] + delta_y * amount
    return math.hypot(point[0] - nearest_x, point[1] - nearest_y)
