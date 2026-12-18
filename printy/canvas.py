"""Interactive GTK4 DrawingArea canvas for GNOME-style selection & annotations."""

from __future__ import annotations

import math
from typing import Callable, Optional, Tuple

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, Pango, PangoCairo

from .annotations import (
    PALETTE,
    Annotation,
    AnnotationStack,
    Color,
    ToolType,
    render_annotation,
)

Rect = Tuple[float, float, float, float]  # (x, y, w, h) in image pixels

# Prominent circular white corner handles matching GNOME Shell's Screenshot UI
CORNER_HANDLE_RADIUS = 10.5
CORNER_HIT_RADIUS = 18.0
HANDLE_HIT_RADIUS = 12.0
HANDLE_RADIUS = 5.5
EDGE_HIT_TOLERANCE = 8.0


class ScreenshotCanvas(Gtk.DrawingArea):
    """Fullscreen screenshot canvas with GNOME selection handles and Flameshot tools."""

    def __init__(
        self,
        base_surface: cairo.ImageSurface,
        on_state_changed: Optional[Callable[[], None]] = None,
        on_text_requested: Optional[Callable[[float, float, float, float], None]] = None,
        on_selection_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__()
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_focusable(True)

        self.base_surface = base_surface
        self.img_w = float(base_surface.get_width())
        self.img_h = float(base_surface.get_height())

        # Cached scaled background surface for smooth 4K/HiDPI redraws
        self._cache_key: Optional[Tuple[int, int]] = None
        self._scaled_cache: Optional[cairo.ImageSurface] = None

        self._on_state_changed = on_state_changed
        self._on_text_requested = on_text_requested
        self._on_selection_changed = on_selection_changed

        # Flameshot-style: no selection until the user drags one out.
        self.selection: Optional[Rect] = None
        self._last_partial_selection: Optional[Rect] = None
        self._user_modified_selection: bool = False
        self.fullscreen_mode: bool = False

        # Tool state
        self.tool: ToolType = ToolType.SELECT
        self.color: Color = PALETTE[0][1]
        self.stroke_width: float = 4.0
        self.filled: bool = False
        self.font_size: float = 24.0

        # Annotations
        self.stack = AnnotationStack()
        self._active_annotation: Optional[Annotation] = None

        # Drag state
        self._drag_mode: Optional[str] = None
        self._drag_start_img: Tuple[float, float] = (0.0, 0.0)
        self._orig_selection: Optional[Rect] = None

        self.set_draw_func(self._on_draw)

        drag = Gtk.GestureDrag()
        drag.set_button(1)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)

        self._update_cursor("crosshair")

    # ------------------------------------------------------------------
    # Uniform aspect-ratio-preserving coordinate transforms
    # ------------------------------------------------------------------
    def _viewport(
        self, width: Optional[float] = None, height: Optional[float] = None
    ) -> Tuple[float, float, float]:
        """Return (scale, offset_x, offset_y) mapping image px -> widget logical px.

        Uses uniform scaling so multi-monitor screenshots are never stretched.
        """
        w = max(1.0, float(width if width is not None else self.get_width()))
        h = max(1.0, float(height if height is not None else self.get_height()))
        scale = min(w / self.img_w, h / self.img_h)
        draw_w = self.img_w * scale
        draw_h = self.img_h * scale
        off_x = (w - draw_w) / 2.0
        off_y = (h - draw_h) / 2.0
        return scale, off_x, off_y

    def _inv_scale(self) -> float:
        scale, _, _ = self._viewport()
        return 1.0 / max(1e-6, scale)

    def widget_to_image(self, wx: float, wy: float) -> Tuple[float, float]:
        scale, off_x, off_y = self._viewport()
        ix = (wx - off_x) / scale
        iy = (wy - off_y) / scale
        return (
            max(0.0, min(self.img_w, ix)),
            max(0.0, min(self.img_h, iy)),
        )

    def image_to_widget(self, ix: float, iy: float) -> Tuple[float, float]:
        scale, off_x, off_y = self._viewport()
        return off_x + ix * scale, off_y + iy * scale

    # ------------------------------------------------------------------
    # Public actions
    # ------------------------------------------------------------------
    def set_base_surface(self, surface: cairo.ImageSurface) -> None:
        """Replace base screenshot surface (e.g. after cropping to active monitor)."""
        self.base_surface = surface
        self.img_w = float(surface.get_width())
        self.img_h = float(surface.get_height())
        self._cache_key = None
        self._scaled_cache = None

        if self.selection is not None:
            # Clamp an existing selection within the new monitor bounds
            rx, ry, rw, rh = self.selection
            rw = min(rw, self.img_w)
            rh = min(rh, self.img_h)
            rx = max(0.0, min(self.img_w - rw, rx))
            ry = max(0.0, min(self.img_h - rh, ry))
            self.selection = (rx, ry, rw, rh)
            self._last_partial_selection = self.selection

        self.queue_draw()
        self._notify()
        self._notify_selection()

    def set_tool(self, tool: ToolType) -> None:
        self.tool = tool
        self._update_cursor("text" if tool == ToolType.TEXT else "crosshair")
        self.queue_draw()
        self._notify()

    def is_adjusting_selection(self) -> bool:
        """True while the user is dragging/resizing the selection box."""
        return self._drag_mode in (
            "new_sel", "move", "nw", "n", "ne", "e", "se", "s", "sw", "w"
        )

    def reset_selection_and_annotations(self) -> None:
        """Drop selection and annotations (e.g. after switching to another monitor)."""
        self.selection = None
        self._last_partial_selection = None
        self._user_modified_selection = False
        self.stack.clear()
        self._active_annotation = None
        self.tool = ToolType.SELECT
        self._update_cursor("crosshair")
        self.queue_draw()
        self._notify()
        self._notify_selection()

    def has_selection(self) -> bool:
        return self.selection is not None

    def select_all(self) -> None:
        """Select the whole (monitor) image, like Ctrl+A in Flameshot."""
        self.selection = (0.0, 0.0, self.img_w, self.img_h)
        self._last_partial_selection = self.selection
        self._user_modified_selection = True
        self.queue_draw()
        self._notify()
        self._notify_selection()

    # Backwards-compatible alias
    select_fullscreen = select_all

    def set_selection_mode(self) -> None:
        self.tool = ToolType.SELECT
        self._update_cursor("crosshair")
        self.queue_draw()
        self._notify()

    def selection_widget_rect(self) -> Optional[Rect]:
        """Public accessor: selection rectangle in widget (logical px) coordinates."""
        return self._selection_widget_rect()

    def nudge_selection(self, dx_widget: float, dy_widget: float) -> None:
        """Move the selection box using keyboard arrow keys."""
        if self.fullscreen_mode or self.selection is None:
            return
        inv = self._inv_scale()
        ox, oy, ow, oh = self.selection
        nx = max(0.0, min(self.img_w - ow, ox + dx_widget * inv))
        ny = max(0.0, min(self.img_h - oh, oy + dy_widget * inv))
        self.selection = (nx, ny, ow, oh)
        self._last_partial_selection = self.selection
        self._user_modified_selection = True
        self.queue_draw()
        self._notify_selection()

    def add_text_annotation(self, img_x: float, img_y: float, text: str) -> None:
        if not text.strip():
            return
        inv = self._inv_scale()
        ann = Annotation(
            tool=ToolType.TEXT,
            color=self.color,
            stroke_width=self.stroke_width * inv,
            points=[(img_x, img_y)],
            text=text,
            font_size=self.font_size * inv,
        )
        self.stack.push(ann)
        self.queue_draw()
        self._notify()

    def undo(self) -> None:
        if self.stack.undo():
            self.queue_draw()
            self._notify()

    def redo(self) -> None:
        if self.stack.redo():
            self.queue_draw()
            self._notify()

    def clear_annotations(self) -> None:
        self.stack.clear()
        self._active_annotation = None
        self.queue_draw()
        self._notify()

    def render_export_surface(self) -> cairo.ImageSurface:
        """Render base screenshot + annotations cropped to the selection at native resolution."""
        if self.selection is not None:
            rx, ry, rw, rh = self.selection
        else:
            rx, ry, rw, rh = 0.0, 0.0, self.img_w, self.img_h

        ix = max(0, int(round(rx)))
        iy = max(0, int(round(ry)))
        iw = max(1, min(int(self.img_w) - ix, int(round(rw))))
        ih = max(1, min(int(self.img_h) - iy, int(round(rh))))

        full = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(self.img_w), int(self.img_h))
        fctx = cairo.Context(full)
        fctx.set_source_surface(self.base_surface, 0, 0)
        fctx.paint()

        for ann in self.stack.items:
            render_annotation(fctx, ann, base_surface=self.base_surface)
        full.flush()

        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, iw, ih)
        octx = cairo.Context(out)
        octx.set_source_surface(full, -ix, -iy)
        octx.paint()
        out.flush()
        return out

    # ------------------------------------------------------------------
    # Handle & edge hit-testing (in widget coordinates)
    # ------------------------------------------------------------------
    def _selection_widget_rect(self) -> Optional[Rect]:
        if self.selection is None:
            return None
        x, y, w, h = self.selection
        wx1, wy1 = self.image_to_widget(x, y)
        wx2, wy2 = self.image_to_widget(x + w, y + h)
        return (wx1, wy1, wx2 - wx1, wy2 - wy1)

    def _corner_positions(self, rect: Rect) -> dict[str, Tuple[float, float]]:
        x, y, w, h = rect
        return {
            "nw": (x, y),
            "ne": (x + w, y),
            "se": (x + w, y + h),
            "sw": (x, y + h),
        }

    def _handle_positions(self, rect: Rect) -> dict[str, Tuple[float, float]]:
        """8 Flameshot-style handles: 4 corners + 4 edge midpoints."""
        x, y, w, h = rect
        return {
            "nw": (x, y),
            "n": (x + w / 2.0, y),
            "ne": (x + w, y),
            "e": (x + w, y + h / 2.0),
            "se": (x + w, y + h),
            "s": (x + w / 2.0, y + h),
            "sw": (x, y + h),
            "w": (x, y + h / 2.0),
        }

    def _hit_test_corners(self, wx: float, wy: float) -> Optional[str]:
        """Hit-test the 8 resize handles (name kept for API compatibility)."""
        rect = self._selection_widget_rect()
        if rect is None:
            return None
        _, _, w, h = rect
        # On tiny selections only corners are grabbable so handles don't overlap
        small = w < 40 or h < 40
        for name, (hx, hy) in self._handle_positions(rect).items():
            if small and len(name) == 1:
                continue
            if math.hypot(wx - hx, wy - hy) <= HANDLE_HIT_RADIUS:
                return name
        return None

    def _hit_test_selection(self, wx: float, wy: float) -> Optional[str]:
        corner = self._hit_test_corners(wx, wy)
        if corner is not None:
            return corner

        rect = self._selection_widget_rect()
        if rect is None:
            return None

        x, y, w, h = rect
        in_x = (x - EDGE_HIT_TOLERANCE) <= wx <= (x + w + EDGE_HIT_TOLERANCE)
        in_y = (y - EDGE_HIT_TOLERANCE) <= wy <= (y + h + EDGE_HIT_TOLERANCE)
        if in_x and abs(wy - y) <= EDGE_HIT_TOLERANCE:
            return "n"
        if in_x and abs(wy - (y + h)) <= EDGE_HIT_TOLERANCE:
            return "s"
        if in_y and abs(wx - x) <= EDGE_HIT_TOLERANCE:
            return "w"
        if in_y and abs(wx - (x + w)) <= EDGE_HIT_TOLERANCE:
            return "e"

        if x <= wx <= x + w and y <= wy <= y + h:
            return "move"
        return None

    # ------------------------------------------------------------------
    # Input handlers
    # ------------------------------------------------------------------
    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, wx: float, wy: float) -> None:
        # Allow grabbing the 4 corner handles even while annotating
        corner = self._hit_test_corners(wx, wy)
        if corner is not None:
            self._update_cursor(
                {
                    "nw": "nwse-resize", "se": "nwse-resize",
                    "ne": "nesw-resize", "sw": "nesw-resize",
                    "n": "ns-resize", "s": "ns-resize",
                    "e": "ew-resize", "w": "ew-resize",
                }[corner]
            )
            return

        if self.tool == ToolType.TEXT:
            self._update_cursor("text")
            return
        if self.tool != ToolType.SELECT:
            self._update_cursor("crosshair")
            return

        hit = self._hit_test_selection(wx, wy)
        cursor_map = {
            "n": "ns-resize",
            "s": "ns-resize",
            "e": "ew-resize",
            "w": "ew-resize",
            "move": "move",
        }
        self._update_cursor(cursor_map.get(hit or "", "crosshair"))

    def _on_drag_begin(
        self, _gesture: Gtk.GestureDrag, start_x: float, start_y: float
    ) -> None:
        ix, iy = self.widget_to_image(start_x, start_y)
        self._drag_start_img = (ix, iy)

        # Allow resizing the selection via corner handles even during annotation
        corner = self._hit_test_corners(start_x, start_y)
        if corner is not None:
            self._drag_mode = corner
            self._orig_selection = self.selection
            self.queue_draw()
            return

        if self.tool == ToolType.SELECT:
            hit = self._hit_test_selection(start_x, start_y)
            if hit is not None:
                self._drag_mode = hit
                self._orig_selection = self.selection
            else:
                self._drag_mode = "new_sel"
                self.selection = (ix, iy, 0.0, 0.0)
                self._orig_selection = self.selection
            self.queue_draw()
            self._notify_selection()
            return

        # Drawing tools only act inside the selected area (Flameshot behaviour)
        if self.selection is None or not self._point_in_selection(ix, iy):
            self._drag_mode = None
            return

        if self.tool == ToolType.TEXT:
            self._drag_mode = None
            if self._on_text_requested is not None:
                self._on_text_requested(start_x, start_y, ix, iy)
            return

        if self.tool == ToolType.NUMBER:
            inv = self._inv_scale()
            ann = Annotation(
                tool=ToolType.NUMBER,
                color=self.color,
                stroke_width=self.stroke_width * inv,
                points=[(ix, iy)],
                number=self.stack.next_number(),
            )
            self.stack.push(ann)
            self._drag_mode = None
            self.queue_draw()
            self._notify()
            return

        inv = self._inv_scale()
        self._drag_mode = "draw"
        self._active_annotation = Annotation(
            tool=self.tool,
            color=self.color,
            stroke_width=self.stroke_width * inv,
            filled=self.filled,
            points=[(ix, iy)],
        )
        self.queue_draw()

    def _on_drag_update(
        self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float
    ) -> None:
        if self._drag_mode is None:
            return
        inv = self._inv_scale()
        cur_x = max(0.0, min(self.img_w, self._drag_start_img[0] + offset_x * inv))
        cur_y = max(0.0, min(self.img_h, self._drag_start_img[1] + offset_y * inv))

        if self._drag_mode == "new_sel":
            x1, y1 = self._drag_start_img
            rx = min(x1, cur_x)
            ry = min(y1, cur_y)
            rw = abs(cur_x - x1)
            rh = abs(cur_y - y1)
            self.selection = (rx, ry, rw, rh)
            self.queue_draw()
            self._notify_selection()
            return

        if self._drag_mode == "move" and self._orig_selection is not None:
            ox, oy, ow, oh = self._orig_selection
            nx = max(0.0, min(self.img_w - ow, ox + offset_x * inv))
            ny = max(0.0, min(self.img_h - oh, oy + offset_y * inv))
            self.selection = (nx, ny, ow, oh)
            self._last_partial_selection = self.selection
            self.queue_draw()
            self._notify_selection()
            return

        if (
            self._drag_mode in ("nw", "n", "ne", "e", "se", "s", "sw", "w")
            and self._orig_selection is not None
        ):
            ox, oy, ow, oh = self._orig_selection
            left, top, right, bottom = ox, oy, ox + ow, oy + oh
            dx = offset_x * inv
            dy = offset_y * inv

            if "w" in self._drag_mode:
                left = max(0.0, min(right - 16.0, left + dx))
            if "e" in self._drag_mode:
                right = min(self.img_w, max(left + 16.0, right + dx))
            if "n" in self._drag_mode:
                top = max(0.0, min(bottom - 16.0, top + dy))
            if "s" in self._drag_mode:
                bottom = min(self.img_h, max(top + 16.0, bottom + dy))

            self.selection = (left, top, right - left, bottom - top)
            self._last_partial_selection = self.selection
            self.queue_draw()
            self._notify_selection()
            return

        if self._drag_mode == "draw" and self._active_annotation is not None:
            if self.tool in (ToolType.PENCIL, ToolType.HIGHLIGHTER):
                last = self._active_annotation.points[-1]
                if math.hypot(cur_x - last[0], cur_y - last[1]) >= 2.0:
                    self._active_annotation.points.append((cur_x, cur_y))
            else:
                if len(self._active_annotation.points) == 1:
                    self._active_annotation.points.append((cur_x, cur_y))
                else:
                    self._active_annotation.points[-1] = (cur_x, cur_y)
            self.queue_draw()

    def _on_drag_end(
        self, _gesture: Gtk.GestureDrag, _offset_x: float, _offset_y: float
    ) -> None:
        if self._drag_mode == "new_sel" and self.selection is not None:
            _, _, rw, rh = self.selection
            if rw < 8.0 or rh < 8.0:
                self.selection = self._last_partial_selection
            else:
                self._last_partial_selection = self.selection
                self._user_modified_selection = True
        elif self._drag_mode in ("move", "nw", "n", "ne", "e", "se", "s", "sw", "w"):
            self._user_modified_selection = True
        elif self._drag_mode == "draw" and self._active_annotation is not None:
            if self._active_annotation.is_valid():
                self.stack.push(self._active_annotation)
            self._active_annotation = None

        self._drag_mode = None
        self._orig_selection = None
        self.queue_draw()
        self._notify()
        self._notify_selection()

    # ------------------------------------------------------------------
    # Cached scaled background + GNOME Shell Screenshot UI rendering
    # ------------------------------------------------------------------
    def _ensure_scaled_cache(self, width: int, height: int) -> cairo.ImageSurface:
        key = (width, height)
        if self._cache_key == key and self._scaled_cache is not None:
            return self._scaled_cache

        scale, off_x, off_y = self._viewport(width, height)
        cached = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        cctx = cairo.Context(cached)
        cctx.set_source_rgb(0.0, 0.0, 0.0)
        cctx.paint()
        cctx.translate(off_x, off_y)
        cctx.scale(scale, scale)
        cctx.set_source_surface(self.base_surface, 0, 0)
        cctx.get_source().set_filter(cairo.FILTER_BILINEAR)
        cctx.paint()
        cached.flush()

        self._cache_key = key
        self._scaled_cache = cached
        return cached

    def _on_draw(
        self,
        _area: Gtk.DrawingArea,
        ctx: cairo.Context,
        width: int,
        height: int,
    ) -> None:
        if width <= 0 or height <= 0:
            return

        # 1. Blit pre-scaled screenshot from cache (fast even at 4K)
        cached = self._ensure_scaled_cache(width, height)
        ctx.set_source_surface(cached, 0, 0)
        ctx.paint()

        # 2. Draw annotations in image space (clipped to the selection, like Flameshot)
        scale, off_x, off_y = self._viewport(width, height)
        ctx.save()
        ctx.translate(off_x, off_y)
        ctx.scale(scale, scale)
        if self.selection is not None:
            sx_, sy_, sw_, sh_ = self.selection
            ctx.rectangle(sx_, sy_, sw_, sh_)
            ctx.clip()
        for ann in self.stack.items:
            render_annotation(ctx, ann, base_surface=self.base_surface)
        if self._active_annotation is not None:
            render_annotation(
                ctx, self._active_annotation, base_surface=self.base_surface
            )
        ctx.restore()

        # 3. Dim everything outside the selection (whole screen when none yet)
        wrect = self._selection_widget_rect()
        ctx.save()
        ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        ctx.rectangle(0, 0, width, height)
        if wrect is not None:
            ctx.rectangle(*wrect)
        ctx.set_source_rgba(0.0, 0.0, 0.0, 0.55)
        ctx.fill()
        ctx.restore()

        if wrect is None:
            self._draw_hint(ctx, width, height)
            return

        # 4. Flameshot-style selection frame + 8 small round handles
        rx, ry, rw, rh = wrect
        ctx.save()
        ctx.set_source_rgba(0.40, 0.65, 1.0, 1.0)
        ctx.set_line_width(1.5)
        ctx.set_dash([6.0, 4.0])
        ctx.rectangle(rx, ry, rw, rh)
        ctx.stroke()
        ctx.set_dash([])

        if rw >= 12 and rh >= 12:
            small = rw < 40 or rh < 40
            for name, (hx, hy) in self._handle_positions(wrect).items():
                if small and len(name) == 1:
                    continue
                ctx.set_source_rgba(0.0, 0.0, 0.0, 0.45)
                ctx.arc(hx, hy, HANDLE_RADIUS + 1.2, 0, 2 * math.pi)
                ctx.fill()
                ctx.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                ctx.arc(hx, hy, HANDLE_RADIUS, 0, 2 * math.pi)
                ctx.fill()

        if self.selection is not None:
            _, _, iw, ih = self.selection
            self._draw_dimension_pill(ctx, rx, ry, int(round(iw)), int(round(ih)))
        ctx.restore()

    def _draw_hint(self, ctx: cairo.Context, width: int, height: int) -> None:
        label = "Arraste para selecionar a área  ·  Ctrl+A seleciona tudo  ·  Esc sai"
        layout = PangoCairo.create_layout(ctx)
        font_desc = Pango.FontDescription()
        font_desc.set_family("Cantarell")
        font_desc.set_weight(Pango.Weight.BOLD)
        font_desc.set_absolute_size(15 * Pango.SCALE)
        layout.set_font_description(font_desc)
        layout.set_text(label, -1)
        _, logical = layout.get_pixel_extents()
        bw = logical.width + 36.0
        bh = logical.height + 18.0
        bx = (width - bw) / 2.0
        by = (height - bh) / 2.0
        r = bh / 2.0
        ctx.new_sub_path()
        ctx.arc(bx + bw - r, by + r, r, -math.pi / 2, math.pi / 2)
        ctx.arc(bx + r, by + r, r, math.pi / 2, 3 * math.pi / 2)
        ctx.close_path()
        ctx.set_source_rgba(0.14, 0.14, 0.15, 0.92)
        ctx.fill()
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.94)
        ctx.move_to(bx + 18.0 - logical.x, by + 9.0 - logical.y)
        PangoCairo.show_layout(ctx, layout)

    def _rect_w_for_pill(self, _rx: float, _ry: float) -> float:
        r = self._selection_widget_rect()
        return r[2] if r else 0.0

    def _rect_h_for_pill(self) -> float:
        r = self._selection_widget_rect()
        return r[3] if r else 0.0

    def _draw_dimension_pill(
        self, ctx: cairo.Context, rx: float, ry: float, iw: int, ih: int
    ) -> None:
        label = f"{iw} × {ih}"
        layout = PangoCairo.create_layout(ctx)
        font_desc = Pango.FontDescription()
        font_desc.set_family("Cantarell")
        font_desc.set_weight(Pango.Weight.BOLD)
        font_desc.set_absolute_size(13 * Pango.SCALE)
        layout.set_font_description(font_desc)
        layout.set_text(label, -1)
        _, logical = layout.get_pixel_extents()

        pad_x, pad_y = 10.0, 5.0
        bw = logical.width + pad_x * 2
        bh = logical.height + pad_y * 2
        if self.selection is not None and (
            self._rect_w_for_pill(rx, ry) >= bw + 24.0 and self._rect_h_for_pill() >= bh * 3.0
        ):
            # Roomy selection: keep the size badge inside so the toolbar can use the outside
            bx, by = rx + 10.0, ry + 10.0
        else:
            bx = max(8.0, rx)
            by = ry - bh - 8.0 if ry >= bh + 12.0 else ry + 8.0
        r = bh / 2.0

        ctx.new_sub_path()
        ctx.arc(bx + bw - r, by + r, r, -math.pi / 2, math.pi / 2)
        ctx.arc(bx + r, by + r, r, math.pi / 2, 3 * math.pi / 2)
        ctx.close_path()
        ctx.set_source_rgba(0.14, 0.14, 0.15, 0.92)
        ctx.fill()

        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.94)
        ctx.move_to(bx + pad_x - logical.x, by + pad_y - logical.y)
        PangoCairo.show_layout(ctx, layout)

    def _update_cursor(self, name: str) -> None:
        cursor = Gdk.Cursor.new_from_name(name, None)
        if cursor is not None:
            self.set_cursor(cursor)

    def _point_in_selection(self, ix: float, iy: float) -> bool:
        if self.selection is None:
            return False
        x, y, w, h = self.selection
        return x <= ix <= x + w and y <= iy <= y + h

    def _notify_selection(self) -> None:
        if self._on_selection_changed is not None:
            self._on_selection_changed()

    def _notify(self) -> None:
        if self._on_state_changed is not None:
            self._on_state_changed()
