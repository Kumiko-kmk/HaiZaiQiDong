"""Exact model-space extrema for fitting paths expressed in arbitrary units."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from itertools import pairwise

from core.curves.segments import (
    ArcSegment,
    CubicBezierSegment,
    CurveSegment,
    EllipseSegment,
    LineSegment,
    MoveSegment,
    Point,
    PolylineSegment,
    QuadraticBezierSegment,
)


def _derivative_roots(values: tuple[float, ...]) -> Iterator[float]:
    # A Bezier derivative is a Bezier of consecutive control-point differences.
    if len(values) == 3:
        a, b, c = values
        if (denominator := a - 2 * b + c) != 0:
            yield (a - b) / denominator
        return
    p0, p1, p2, p3 = values
    a = -p0 + 3 * p1 - 3 * p2 + p3
    b = 2 * (p0 - 2 * p1 + p2)
    c = p1 - p0
    if a == 0:
        if b != 0:
            yield -c / b
        return
    discriminant = b * b - 4 * a * c
    if discriminant >= 0:
        # Avoid subtracting nearly equal values for a nearly quadratic cubic.
        q = -0.5 * (b + math.copysign(math.sqrt(discriminant), b))
        yield q / a
        if q:
            yield c / q


def _bezier_extrema(points: tuple[Point, ...]) -> Iterator[Point]:
    for axis in zip(*points):
        for t in _derivative_roots(axis):
            if 0 < t < 1:
                level = points
                while len(level) > 1:
                    level = tuple(
                        (x + t * (u - x), y + t * (v - y))
                        for (x, y), (u, v) in pairwise(level)
                    )
                yield level[0]


def _arc_extrema(segment: ArcSegment | EllipseSegment) -> Iterator[Point]:
    cx, cy = segment.center
    start = math.radians(segment.start_angle % 360)
    sweep = segment.end_angle - segment.start_angle
    if isinstance(segment, ArcSegment):
        rx = ry = segment.radius
        rotation = 0
        if segment.closed and abs(sweep) >= 359.9:
            sweep = 360
    else:
        rx, ry, rotation = segment.rx, segment.ry, math.radians(segment.rotation % 360)
    extent = math.radians(sweep + 360 if sweep < 0 else sweep)
    # Each rotated coordinate has the form c + u*cos(t) + v*sin(t).
    ux, uy = rx * math.cos(rotation), rx * math.sin(rotation)
    vx, vy = -ry * math.sin(rotation), ry * math.cos(rotation)

    def point(angle: float) -> Point:
        c, s = math.cos(angle), math.sin(angle)
        return cx + ux * c + vx * s, cy + uy * c + vy * s

    yield point(start)
    for axis in (math.atan2(vx, ux), math.atan2(vy, uy)):
        for angle in (axis, axis + math.pi):
            if (angle - start) % math.tau < extent:
                yield point(angle)
    yield point(start + extent)


def stroke_extrema(segments: Sequence[CurveSegment]) -> Iterator[Point]:
    """Yield endpoints and all intermediate extrema without tessellating lines."""
    pen = None
    for segment in segments:
        if isinstance(segment, (MoveSegment, LineSegment)):
            pen = segment.to
        elif isinstance(segment, PolylineSegment):
            if segment.points:
                yield from segment.points
                pen = segment.points[-1]
            continue
        elif isinstance(segment, (ArcSegment, EllipseSegment)):
            for pen in _arc_extrema(segment):
                yield pen
            continue
        elif isinstance(segment, (QuadraticBezierSegment, CubicBezierSegment)):
            if pen is None:
                raise ValueError("贝塞尔曲线缺少起点。")
            controls = (segment.c,) if isinstance(segment, QuadraticBezierSegment) else (segment.c1, segment.c2)
            yield from _bezier_extrema((pen, *controls, segment.to))
            pen = segment.to
        if pen is not None:
            yield pen
