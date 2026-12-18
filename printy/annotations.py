"""Annotation data models and Cairo rendering for Printy."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo


Color = Tuple[float, float, float, float]  # RGBA in [0.0, 1.0]
Point = Tuple[float, float]


class ToolType(str, Enum):
    SELECT = "select"
    PENCIL = "pencil"
    HIGHLIGHTER = "highlighter"
    LINE = "line"
    ARROW = "arrow"
    RECTANGLE = "rectangle"
    ELLIPSE = "ellipse"
    TEXT = "text"
    REDACT = "redact"  # Irreversible solid blackout redaction (safe against Depix)
    NUMBER = "number"


# GNOME Adwaita inspired color palette
PALETTE: List[Tuple[str, Color]] = [
    ("Vermelho", (0.93, 0.20, 0.22, 1.0)),
    ("Laranja", (1.00, 0.47, 0.00, 1.0)),
    ("Amarelo", (0.96, 0.83, 0.18, 1.0)),
    ("Verde", (0.20, 0.82, 0.48, 1.0)),
    ("Azul", (0.21, 0.52, 0.89, 1.0)),
    ("Roxo", (0.57, 0.25, 0.67, 1.0)),
    ("Branco", (1.00, 1.00, 1.00, 1.0)),
    ("Preto", (0.10, 0.10, 0.12, 1.0)),
]


@dataclass
class Annotation:
    """Single drawable annotation stored in image-pixel coordinates."""

    tool: ToolType
    color: Color
    stroke_width: float = 4.0
    filled: bool = False
    points: List[Point] = field(default_factory=list)
    text: str = ""
    font_size: float = 24.0
    number: int = 1

    def is_valid(self) -> bool:
        if self.tool == ToolType.TEXT:
            return bool(self.text.strip()) and len(self.points) >= 1
        if self.tool == ToolType.NUMBER:
            return len(self.points) >= 1
        if self.tool in (ToolType.PENCIL, ToolType.HIGHLIGHTER):
            return len(self.points) >= 2
        if len(self.points) < 2:
            return False
        (x1, y1), (x2, y2) = self.points[0], self.points[-1]
        if self.tool in (ToolType.RECTANGLE, ToolType.ELLIPSE, ToolType.REDACT):
            # Both dimensions must be meaningful so invisible shapes never enter undo
            return abs(x2 - x1) >= 3.0 and abs(y2 - y1) >= 3.0
        return math.hypot(x2 - x1, y2 - y1) >= 3.0


def render_annotation(
    ctx: cairo.Context,
    ann: Annotation,
    base_surface: Optional[cairo.ImageSurface] = None,  # kept for API compatibility
) -> None:
    """Render a single annotation onto `ctx` (in image-pixel coordinates)."""
    if not ann.points:
        return

    ctx.save()
    r, g, b, a = ann.color

    if ann.tool == ToolType.PENCIL:
        _draw_freehand(ctx, ann.points, (r, g, b, a), ann.stroke_width)
    elif ann.tool == ToolType.HIGHLIGHTER:
        _draw_freehand(
            ctx,
            ann.points,
            (r, g, b, 0.38),
            max(ann.stroke_width * 3.5, 16.0),
            cap=cairo.LINE_CAP_SQUARE,
        )
    elif ann.tool == ToolType.LINE:
        _draw_line(ctx, ann.points[0], ann.points[-1], (r, g, b, a), ann.stroke_width)
    elif ann.tool == ToolType.ARROW:
        _draw_arrow(ctx, ann.points[0], ann.points[-1], (r, g, b, a), ann.stroke_width)
    elif ann.tool == ToolType.RECTANGLE:
        _draw_rectangle(
            ctx, ann.points[0], ann.points[-1], (r, g, b, a), ann.stroke_width, ann.filled
        )
    elif ann.tool == ToolType.ELLIPSE:
        _draw_ellipse(
            ctx, ann.points[0], ann.points[-1], (r, g, b, a), ann.stroke_width, ann.filled
        )
    elif ann.tool == ToolType.TEXT:
        _draw_text(ctx, ann.points[0], ann.text, (r, g, b, a), ann.font_size)
    elif ann.tool == ToolType.REDACT:
        _draw_redact(ctx, ann.points[0], ann.points[-1])
    elif ann.tool == ToolType.NUMBER:
        _draw_number_badge(ctx, ann.points[0], ann.number, (r, g, b, a), ann.stroke_width)

    ctx.restore()


def _draw_freehand(
    ctx: cairo.Context,
    points: List[Point],
    color: Color,
    width: float,
    cap: int = cairo.LINE_CAP_ROUND,
) -> None:
    if len(points) < 2:
        return
    ctx.set_source_rgba(*color)
    ctx.set_line_width(width)
    ctx.set_line_cap(cap)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.move_to(*points[0])
    for i in range(1, len(points) - 1):
        mx = (points[i][0] + points[i + 1][0]) / 2.0
        my = (points[i][1] + points[i + 1][1]) / 2.0
        ctx.curve_to(points[i][0], points[i][1], points[i][0], points[i][1], mx, my)
    ctx.line_to(*points[-1])
    ctx.stroke()


def _draw_line(
    ctx: cairo.Context, p1: Point, p2: Point, color: Color, width: float
) -> None:
    ctx.set_source_rgba(*color)
    ctx.set_line_width(width)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(*p1)
    ctx.line_to(*p2)
    ctx.stroke()


def _draw_arrow(
    ctx: cairo.Context, p1: Point, p2: Point, color: Color, width: float
) -> None:
    x1, y1 = p1
    x2, y2 = p2
    dx = x2 - x1
    dy = y2 - y1
    length = math.hypot(dx, dy)
    if length < 1.0:
        return

    angle = math.atan2(dy, dx)
    head_len = max(width * 3.8, 16.0)
    head_len = min(head_len, length * 0.55)
    head_angle = math.pi / 6.5

    shaft_end_x = x2 - (head_len * 0.65) * math.cos(angle)
    shaft_end_y = y2 - (head_len * 0.65) * math.sin(angle)

    ctx.set_source_rgba(*color)
    ctx.set_line_width(width)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(x1, y1)
    ctx.line_to(shaft_end_x, shaft_end_y)
    ctx.stroke()

    left_x = x2 - head_len * math.cos(angle - head_angle)
    left_y = y2 - head_len * math.sin(angle - head_angle)
    right_x = x2 - head_len * math.cos(angle + head_angle)
    right_y = y2 - head_len * math.sin(angle + head_angle)

    ctx.move_to(x2, y2)
    ctx.line_to(left_x, left_y)
    ctx.line_to(right_x, right_y)
    ctx.close_path()
    ctx.fill()


def _draw_rectangle(
    ctx: cairo.Context,
    p1: Point,
    p2: Point,
    color: Color,
    width: float,
    filled: bool,
) -> None:
    x = min(p1[0], p2[0])
    y = min(p1[1], p2[1])
    w = abs(p2[0] - p1[0])
    h = abs(p2[1] - p1[1])
    if w < 1.0 or h < 1.0:
        return

    radius = min(6.0, w / 4.0, h / 4.0)
    _rounded_rect_path(ctx, x, y, w, h, radius)
    if filled:
        ctx.set_source_rgba(color[0], color[1], color[2], color[3] * 0.35)
        ctx.fill_preserve()
    ctx.set_source_rgba(*color)
    ctx.set_line_width(width)
    ctx.stroke()


def _draw_ellipse(
    ctx: cairo.Context,
    p1: Point,
    p2: Point,
    color: Color,
    width: float,
    filled: bool,
) -> None:
    cx = (p1[0] + p2[0]) / 2.0
    cy = (p1[1] + p2[1]) / 2.0
    rx = abs(p2[0] - p1[0]) / 2.0
    ry = abs(p2[1] - p1[1]) / 2.0
    if rx < 1.0 or ry < 1.0:
        return

    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(rx, ry)
    ctx.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
    ctx.restore()

    if filled:
        ctx.set_source_rgba(color[0], color[1], color[2], color[3] * 0.35)
        ctx.fill_preserve()
    ctx.set_source_rgba(*color)
    ctx.set_line_width(width)
    ctx.stroke()


def _draw_text(
    ctx: cairo.Context,
    pos: Point,
    text: str,
    color: Color,
    font_size: float,
) -> None:
    if not text:
        return

    layout = PangoCairo.create_layout(ctx)
    font_desc = Pango.FontDescription()
    font_desc.set_family("Cantarell")
    font_desc.set_weight(Pango.Weight.BOLD)
    # Use absolute pixel size so slider values match image pixels accurately
    font_desc.set_absolute_size(max(8.0, float(font_size)) * Pango.SCALE)
    layout.set_font_description(font_desc)
    layout.set_text(text, -1)

    x, y = pos
    ctx.move_to(x + 1.5, y + 1.5)
    ctx.set_source_rgba(0.0, 0.0, 0.0, 0.65)
    PangoCairo.show_layout(ctx, layout)

    ctx.move_to(x, y)
    ctx.set_source_rgba(*color)
    PangoCairo.show_layout(ctx, layout)


def _draw_redact(ctx: cairo.Context, p1: Point, p2: Point) -> None:
    """Draw a 100% opaque solid blackout bar (irreversible, safe against Depix)."""
    x = min(p1[0], p2[0])
    y = min(p1[1], p2[1])
    w = abs(p2[0] - p1[0])
    h = abs(p2[1] - p1[1])
    if w < 1.0 or h < 1.0:
        return

    ctx.set_source_rgba(0.05, 0.05, 0.06, 1.0)
    ctx.rectangle(x, y, w, h)
    ctx.fill()


def _draw_number_badge(
    ctx: cairo.Context,
    pos: Point,
    number: int,
    color: Color,
    stroke_width: float,
) -> None:
    x, y = pos
    radius = max(14.0, stroke_width * 2.5 + 8.0)

    ctx.set_source_rgba(0.0, 0.0, 0.0, 0.45)
    ctx.arc(x, y + 1.5, radius + 1.5, 0.0, 2.0 * math.pi)
    ctx.fill()

    ctx.set_source_rgba(*color)
    ctx.arc(x, y, radius, 0.0, 2.0 * math.pi)
    ctx.fill()

    ctx.set_source_rgba(1.0, 1.0, 1.0, 0.92)
    ctx.set_line_width(2.0)
    ctx.arc(x, y, radius, 0.0, 2.0 * math.pi)
    ctx.stroke()

    luminance = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    text_color = (0.08, 0.08, 0.10, 1.0) if luminance > 0.65 else (1.0, 1.0, 1.0, 1.0)

    layout = PangoCairo.create_layout(ctx)
    font_desc = Pango.FontDescription()
    font_desc.set_family("Cantarell")
    font_desc.set_weight(Pango.Weight.BOLD)
    font_desc.set_absolute_size(max(12.0, radius * 1.15) * Pango.SCALE)
    layout.set_font_description(font_desc)
    layout.set_text(str(number), -1)
    _, logical = layout.get_pixel_extents()

    ctx.set_source_rgba(*text_color)
    ctx.move_to(x - logical.width / 2.0 - logical.x, y - logical.height / 2.0 - logical.y)
    PangoCairo.show_layout(ctx, layout)


def _rounded_rect_path(
    ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float
) -> None:
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


class AnnotationStack:
    """Snapshot-based undo/redo manager (supports undoable clear)."""

    def __init__(self) -> None:
        self._items: List[Annotation] = []
        self._undo_history: List[List[Annotation]] = []
        self._redo_history: List[List[Annotation]] = []
        self._next_number: int = 1

    @property
    def items(self) -> List[Annotation]:
        return self._items

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_history)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_history)

    def next_number(self) -> int:
        return self._next_number

    def push(self, ann: Annotation) -> None:
        self._undo_history.append(list(self._items))
        self._items.append(ann)
        self._redo_history.clear()
        self._recompute_next_number()

    def undo(self) -> bool:
        if not self._undo_history:
            return False
        self._redo_history.append(list(self._items))
        self._items = self._undo_history.pop()
        self._recompute_next_number()
        return True

    def redo(self) -> bool:
        if not self._redo_history:
            return False
        self._undo_history.append(list(self._items))
        self._items = self._redo_history.pop()
        self._recompute_next_number()
        return True

    def clear(self) -> None:
        if not self._items:
            return
        self._undo_history.append(list(self._items))
        self._items = []
        self._redo_history.clear()
        self._recompute_next_number()

    def _recompute_next_number(self) -> None:
        max_num = 0
        for item in self._items:
            if item.tool == ToolType.NUMBER and item.number > max_num:
                max_num = item.number
        self._next_number = max_num + 1
