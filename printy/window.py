"""Fullscreen Flameshot-styled capture overlay for Printy."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .annotations import PALETTE, Color, ToolType
from .canvas import ScreenshotCanvas
from .capture import crop_surface_to_monitor
from .clipboard import (
    copy_surface_to_clipboard_async,
    default_screenshot_filename,
    get_default_screenshots_dir,
    save_surface_to_file,
    send_notification,
)

# Crisp 18x18 inline SVG paths for each annotation tool (rasterized at 2x for HiDPI)
TOOL_SPECS: list[Tuple[ToolType, str, str, str]] = [
    (
        ToolType.ARROW,
        "Seta (A)",
        "A",
        '<path d="M3.5 14.5L14 4M8.5 4H14v5.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    (
        ToolType.PENCIL,
        "Lápis / Mão livre (P)",
        "P",
        '<path d="M13.5 2.5l2 2L6 14l-3 1 1-3 9.5-9.5z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>',
    ),
    (
        ToolType.HIGHLIGHTER,
        "Marca-texto (H)",
        "H",
        '<path d="M11 3l4 4-6.5 6.5-4-4L11 3zM3 15.5h5.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    (
        ToolType.LINE,
        "Linha (L)",
        "L",
        '<line x1="3.5" y1="14.5" x2="14.5" y2="3.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    ),
    (
        ToolType.RECTANGLE,
        "Retângulo (R)",
        "R",
        '<rect x="3" y="4.5" width="12" height="9" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.8"/>',
    ),
    (
        ToolType.ELLIPSE,
        "Círculo / Elipse (C)",
        "C",
        '<ellipse cx="9" cy="9" rx="6" ry="5" fill="none" stroke="currentColor" stroke-width="1.8"/>',
    ),
    (
        ToolType.TEXT,
        "Texto (T)",
        "T",
        '<path d="M4 4.5h10M9 4.5v9.5M6.5 14h5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    ),
    (
        ToolType.REDACT,
        "Censurar / Tarja sólida (B)",
        "B",
        '<rect x="2.5" y="5" width="13" height="8" rx="1.5" fill="currentColor"/>'
        '<line x1="4" y1="14.5" x2="14" y2="3.5" stroke="#1c1c1e" stroke-width="1.8" stroke-linecap="round"/>',
    ),
    (
        ToolType.NUMBER,
        "Numeração 1, 2, 3 (N)",
        "N",
        '<circle cx="9" cy="9" r="6.5" fill="none" stroke="currentColor" stroke-width="1.8"/>'
        '<path d="M8 6.5L9.5 5.5v7M7.8 12.5h3.2" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
]


WINDOW_CSS = """
window.printy-overlay {
    background-color: #000000;
}

.printy-audio-toggle {
    border-radius: 9999px;
    padding: 6px 12px;
    color: rgba(255, 255, 255, 0.78);
    background-color: transparent;
    border: none;
    font-size: 13px;
    font-weight: 500;
}

.printy-audio-toggle:hover {
    background-color: rgba(255, 255, 255, 0.12);
}

.printy-audio-toggle:checked {
    background-color: rgba(224, 27, 36, 0.85);
    color: #ffffff;
}

window.printy-rec-window {
    background-color: transparent;
}

.printy-rec-pill {
    background-color: rgba(28, 28, 30, 0.96);
    border-radius: 9999px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    padding: 8px 14px;
}

.printy-rec-dot {
    min-width: 12px;
    min-height: 12px;
    border-radius: 9999px;
    background-color: #e01b24;
}

.printy-rec-timer {
    color: #ffffff;
    font-size: 15px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
}

.printy-rec-stop-btn {
    border-radius: 9999px;
    padding: 6px 14px;
    background-color: #e01b24;
    color: #ffffff;
    font-weight: 600;
    border: none;
}

.printy-rec-stop-btn:hover {
    background-color: #f66151;
}

.printy-annotate-pill {
    background-color: rgba(34, 34, 36, 0.96);
    border-radius: 9999px;
    border: 1px solid rgba(255, 255, 255, 0.10);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.50);
    padding: 6px 10px;
}

.printy-tool-btn {
    min-width: 36px;
    min-height: 36px;
    padding: 0;
    border-radius: 9999px;
    color: rgba(255, 255, 255, 0.88);
    background-color: transparent;
    border: none;
    transition: background-color 140ms ease;
}

.printy-tool-btn:hover {
    background-color: rgba(255, 255, 255, 0.14);
}

.printy-tool-btn:checked {
    background-color: #3584e4;
    color: #ffffff;
}

.printy-tool-btn:disabled {
    opacity: 0.35;
}

.printy-sep {
    background-color: rgba(255, 255, 255, 0.16);
    min-width: 1px;
    margin: 6px 4px;
}

.printy-swatch-btn {
    min-width: 32px;
    min-height: 32px;
    padding: 0;
    border-radius: 9999px;
    background-color: transparent;
    border: none;
}

.printy-swatch-btn:hover {
    background-color: rgba(255, 255, 255, 0.14);
}

.printy-text-entry {
    background-color: rgba(24, 24, 28, 0.90);
    color: #ffffff;
    border: 2px solid #3584e4;
    border-radius: 10px;
    padding: 6px 10px;
    font-weight: 700;
    font-size: 16px;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45);
}

/* Flameshot-style floating toolbar */
.printy-toolbar {
    background-color: rgba(32, 32, 34, 0.97);
    border-radius: 8px;
    border: 1px solid rgba(255, 255, 255, 0.12);
    box-shadow: 0 6px 22px rgba(0, 0, 0, 0.55);
    padding: 4px 6px;
}

.printy-toolbar .printy-tool-btn {
    min-width: 32px;
    min-height: 32px;
    border-radius: 6px;
}

.printy-toolbar menubutton.printy-tool-btn > button {
    background-color: transparent;
    background-image: none;
    border: none;
    box-shadow: none;
    min-width: 32px;
    min-height: 32px;
    padding: 0;
    border-radius: 6px;
    color: inherit;
}

.printy-toolbar menubutton.printy-tool-btn > button:hover {
    background-color: rgba(255, 255, 255, 0.14);
}

.printy-toolbar .printy-sep {
    margin: 4px 4px;
}

.printy-toolbar .printy-accept {
    color: #57e389;
}

.printy-toolbar .printy-close:hover {
    background-color: rgba(224, 27, 36, 0.85);
    color: #ffffff;
}

.printy-toolbar .printy-record {
    color: #ff7b63;
}
"""


def _svg_icon_image(svg_inner: str, size: int = 18, viewbox: int = 18) -> Gtk.Image:
    # Rasterize at 2x resolution so icons stay crisp on HiDPI displays
    render_px = size * 2
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{render_px}" height="{render_px}" '
        f'viewBox="0 0 {viewbox} {viewbox}" color="#ffffff">{svg_inner}</svg>'
    ).encode("utf-8")
    texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(svg))
    img = Gtk.Image.new_from_paintable(texture)
    img.set_pixel_size(size)
    return img


def _set_a11y_label(widget: Gtk.Widget, label: str) -> None:
    widget.update_property([Gtk.AccessibleProperty.LABEL], [label])


class PrintyWindow(Adw.ApplicationWindow):
    """Borderless fullscreen overlay: drag to select, then a floating toolbar."""

    def __init__(
        self,
        app: Adw.Application,
        surface: cairo.ImageSurface,
        on_start_recording=None,
        crop_to_active_monitor: bool = True,
    ) -> None:
        super().__init__(application=app, title="Printy")
        self.add_css_class("printy-overlay")
        self.set_decorated(False)

        self._load_css()

        self._on_start_recording = on_start_recording
        self._crop_to_active_monitor = crop_to_active_monitor
        self._full_base_surface = surface
        self._monitor_cropped = False
        self._active_monitor_geom: Optional[Tuple[int, int, int, int]] = None
        self._monitor_buttons: List[Tuple[Gdk.Monitor, Gtk.ToggleButton]] = []
        self._tool_buttons: Dict[ToolType, Gtk.ToggleButton] = {}
        self._swatch_areas: List[Gtk.DrawingArea] = []
        self._updating_ui = False
        self._pending_text_img_pos: Optional[Tuple[float, float]] = None

        # Toast overlay so errors never cause silent data loss
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        # Root overlay
        self._overlay = Gtk.Overlay()
        self._toast_overlay.set_child(self._overlay)

        # Interactive screenshot canvas (starts with NO selection, like Flameshot)
        self.canvas = ScreenshotCanvas(
            base_surface=surface,
            on_state_changed=self._sync_ui_state,
            on_text_requested=self._open_text_entry,
            on_selection_changed=self._on_selection_changed,
        )
        self.canvas.connect("resize", lambda _w, _x, _y: self._position_toolbar())
        self._overlay.set_child(self.canvas)

        # Inline floating text entry (created before toolbars so callbacks always see it)
        self._text_entry = Gtk.Entry()
        self._text_entry.add_css_class("printy-text-entry")
        self._text_entry.set_placeholder_text("Digite o texto e pressione Enter...")
        self._text_entry.set_width_chars(22)
        self._text_entry.set_halign(Gtk.Align.START)
        self._text_entry.set_valign(Gtk.Align.START)
        self._text_entry.set_visible(False)
        self._text_entry.connect("activate", self._commit_text_entry)
        _set_a11y_label(self._text_entry, "Texto da anotação")

        # Flameshot-style toolbar: floats next to the selection, adapting to free space
        self._toolbar = self._build_toolbar()
        self._toolbar.set_halign(Gtk.Align.START)
        self._toolbar.set_valign(Gtk.Align.START)
        self._toolbar.set_visible(False)
        self._overlay.add_overlay(self._toolbar)

        # Compact top monitor switcher (only visible when >1 monitor is connected)
        self._monitor_bar = self._build_monitor_bar()
        if self._monitor_bar is not None:
            self._overlay.add_overlay(self._monitor_bar)

        self._overlay.add_overlay(self._text_entry)

        # Capture-phase keyboard handler so Enter reliably copies even after toolbar clicks
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        self._sync_ui_state()
        if self._crop_to_active_monitor:
            self.connect("realize", self._on_realize_watch_monitor)
        self.fullscreen()

    def _build_monitor_bar(self) -> Optional[Gtk.Box]:
        if not self._crop_to_active_monitor:
            return None
        display = Gdk.Display.get_default()
        if display is None:
            return None
        monitors_model = display.get_monitors()
        n_monitors = monitors_model.get_n_items()
        if n_monitors <= 1:
            return None

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        bar.add_css_class("printy-annotate-pill")
        bar.set_halign(Gtk.Align.CENTER)
        bar.set_valign(Gtk.Align.START)
        bar.set_margin_top(16)

        first_btn: Optional[Gtk.ToggleButton] = None
        for idx in range(n_monitors):
            mon = monitors_model.get_item(idx)
            if mon is None:
                continue
            conn = mon.get_connector() or f"Monitor {idx + 1}"
            g = mon.get_geometry()
            btn = Gtk.ToggleButton(label=f"Tela {idx + 1}")
            btn.add_css_class("printy-audio-toggle")
            btn.set_tooltip_text(f"{conn} ({g.width}×{g.height})")
            _set_a11y_label(btn, f"Selecionar {conn}")
            if first_btn is None:
                first_btn = btn
            else:
                btn.set_group(first_btn)
            btn.connect("toggled", self._on_monitor_btn_toggled, mon)
            bar.append(btn)
            self._monitor_buttons.append((mon, btn))

        return bar

    def _on_monitor_btn_toggled(
        self, btn: Gtk.ToggleButton, monitor: Gdk.Monitor
    ) -> None:
        if self._updating_ui or not btn.get_active():
            return
        self._apply_monitor(monitor, move_window=True)

    def _on_realize_watch_monitor(self, _win: Gtk.Window) -> None:
        """Listen for Wayland enter-monitor so we detect the mouse's monitor reliably."""
        gdk_surface = self.get_surface()
        if gdk_surface is not None:
            gdk_surface.connect("enter-monitor", self._on_surface_enter_monitor)
            display = self.get_display()
            if display is not None:
                active_mon = display.get_monitor_at_surface(gdk_surface)
                if active_mon is not None:
                    self._apply_monitor(active_mon, move_window=False)

    def _on_surface_enter_monitor(
        self, _surface: Gdk.Surface, monitor: Gdk.Monitor
    ) -> None:
        if not self._monitor_cropped:
            self._apply_monitor(monitor, move_window=False)

    def _apply_monitor(self, active_mon: Gdk.Monitor, move_window: bool) -> None:
        display = self.get_display()
        if display is None:
            return

        monitors_model = display.get_monitors()
        n_monitors = monitors_model.get_n_items()
        if n_monitors <= 1:
            return

        geoms: list[tuple[int, int, int, int]] = []
        for idx in range(n_monitors):
            mon = monitors_model.get_item(idx)
            if mon is None:
                continue
            g = mon.get_geometry()
            geoms.append((g.x, g.y, g.width, g.height))

        ag = active_mon.get_geometry()
        active_geom = (ag.x, ag.y, ag.width, ag.height)
        self._active_monitor_geom = active_geom
        self._monitor_cropped = True

        cropped, _offset = crop_surface_to_monitor(
            self._full_base_surface, geoms, active_geom
        )
        self.canvas.set_base_surface(cropped)
        if move_window:
            self.canvas.reset_selection_and_annotations()
            self._cancel_text_entry()
            self.fullscreen_on_monitor(active_mon)

        # Highlight active monitor in the top switcher bar
        self._updating_ui = True
        try:
            for mon, btn in self._monitor_buttons:
                if mon is active_mon:
                    btn.set_active(True)
                    break
        finally:
            self._updating_ui = False

    def _load_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(WINDOW_CSS.encode("utf-8"))
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self._toast_overlay.add_toast(toast)

    # ------------------------------------------------------------------
    # Flameshot-style floating toolbar
    # ------------------------------------------------------------------
    def _tb_button(self, icon: str, tooltip: str, callback) -> Gtk.Button:
        btn = Gtk.Button.new_from_icon_name(icon)
        btn.add_css_class("printy-tool-btn")
        btn.set_tooltip_text(tooltip)
        _set_a11y_label(btn, tooltip)
        btn.connect("clicked", lambda _b: callback())
        return btn

    def _build_toolbar(self) -> Gtk.Box:
        """One bar with drawing tools, style, undo/redo and the export actions.

        It is a vertical box of two rows (tools / actions). When there is enough
        horizontal room the rows sit side by side (single line); on narrow
        monitors they stack so the bar never leaves the screen.
        """
        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        outer.add_css_class("printy-toolbar")

        tools_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        actions_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self._tb_tools_row = tools_row
        self._tb_actions_row = actions_row

        # --- Drawing tools (click again to go back to move/resize) ---
        for tool, tooltip, _key, svg_inner in TOOL_SPECS:
            btn = Gtk.ToggleButton()
            btn.add_css_class("printy-tool-btn")
            btn.set_tooltip_text(tooltip)
            _set_a11y_label(btn, tooltip)
            btn.set_child(_svg_icon_image(svg_inner))
            btn.connect("toggled", self._on_tool_toggled, tool)
            tools_row.append(btn)
            self._tool_buttons[tool] = btn

        tools_row.append(self._make_separator())

        # --- Color + style ---
        self._color_dot = Gtk.DrawingArea()
        # Fixed size, centred: otherwise it stretches to fill the whole 32px button
        self._color_dot.set_content_width(16)
        self._color_dot.set_content_height(16)
        self._color_dot.set_halign(Gtk.Align.CENTER)
        self._color_dot.set_valign(Gtk.Align.CENTER)
        self._color_dot.set_draw_func(self._draw_color_dot)

        self._color_popover = self._build_color_popover()
        color_btn = Gtk.MenuButton()
        color_btn.add_css_class("printy-tool-btn")
        color_btn.set_tooltip_text("Cor da anotação")
        _set_a11y_label(color_btn, "Escolher cor da anotação")
        color_btn.set_child(self._color_dot)
        color_btn.set_popover(self._color_popover)
        tools_row.append(color_btn)

        self._style_popover = self._build_style_popover()
        style_btn = Gtk.MenuButton()
        style_btn.add_css_class("printy-tool-btn")
        style_btn.set_tooltip_text("Espessura, fonte e preenchimento")
        _set_a11y_label(style_btn, "Espessura, fonte e preenchimento")
        style_btn.set_icon_name("preferences-other-symbolic")
        style_btn.set_popover(self._style_popover)
        tools_row.append(style_btn)

        tools_row.append(self._make_separator())

        # --- Undo / redo / clear ---
        self._undo_btn = self._tb_button(
            "edit-undo-symbolic", "Desfazer (Ctrl+Z)", lambda: self.canvas.undo()
        )
        self._redo_btn = self._tb_button(
            "edit-redo-symbolic", "Refazer (Ctrl+Y)", lambda: self.canvas.redo()
        )
        self._clear_btn = self._tb_button(
            "user-trash-symbolic",
            "Limpar anotações (desfazível com Ctrl+Z)",
            lambda: self.canvas.clear_annotations(),
        )
        tools_row.append(self._undo_btn)
        tools_row.append(self._redo_btn)
        tools_row.append(self._clear_btn)

        # --- Screen recording (opens audio options) ---
        self._record_popover = self._build_record_popover()
        record_btn = Gtk.MenuButton()
        record_btn.add_css_class("printy-tool-btn")
        record_btn.add_css_class("printy-record")
        record_btn.set_icon_name("camera-video-symbolic")
        record_btn.set_tooltip_text("Gravar esta área em vídeo (MP4)")
        _set_a11y_label(record_btn, "Gravar esta área em vídeo")
        record_btn.set_popover(self._record_popover)
        actions_row.append(record_btn)

        actions_row.append(self._make_separator())

        # --- Export actions ---
        actions_row.append(
            self._tb_button(
                "document-save-as-symbolic",
                "Salvar como... (Ctrl+Shift+S)",
                self._action_save_as,
            )
        )
        actions_row.append(
            self._tb_button(
                "document-save-symbolic",
                "Salvar em Imagens e copiar (Ctrl+S)",
                self._action_save_quick,
            )
        )
        copy_btn = self._tb_button(
            "edit-copy-symbolic",
            "Copiar para a área de transferência (Enter / Ctrl+C)",
            self._action_copy,
        )
        copy_btn.add_css_class("printy-accept")
        actions_row.append(copy_btn)
        close_btn = self._tb_button(
            "window-close-symbolic", "Fechar (Esc)", self.close
        )
        close_btn.add_css_class("printy-close")
        actions_row.append(close_btn)

        outer.append(tools_row)
        outer.append(actions_row)
        return outer

    def _build_record_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(12)

        title = Gtk.Label(label="Gravar vídeo (MP4)", xalign=0)
        title.add_css_class("heading")
        box.append(title)

        def _row(text: str, active: bool, a11y: str) -> Gtk.Switch:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            lbl = Gtk.Label(label=text, xalign=0, hexpand=True)
            sw = Gtk.Switch()
            sw.set_active(active)
            sw.set_valign(Gtk.Align.CENTER)
            _set_a11y_label(sw, a11y)
            row.append(lbl)
            row.append(sw)
            box.append(row)
            return sw

        self._sys_audio_btn = _row("Som do sistema", True, "Gravar som do sistema")
        self._mic_audio_btn = _row("Microfone", False, "Gravar microfone")

        start = Gtk.Button(label="Iniciar gravação")
        start.add_css_class("destructive-action")
        start.connect("clicked", lambda _b: self._action_start_recording())
        box.append(start)

        pop.set_child(box)
        return pop

    # ------------------------------------------------------------------
    # Toolbar placement (below the selection, else above, else inside)
    # ------------------------------------------------------------------
    def _on_selection_changed(self) -> None:
        self._position_toolbar()

    def _position_toolbar(self) -> None:
        rect = self.canvas.selection_widget_rect()
        adjusting = self.canvas.is_adjusting_selection()
        if rect is None or adjusting:
            self._toolbar.set_visible(False)
            return

        area_w = self.canvas.get_width()
        area_h = self.canvas.get_height()
        if area_w <= 0 or area_h <= 0:
            return

        margin = 8
        gap = 10
        rx, ry, rw, rh = rect

        # 1. One line if it fits, otherwise stack the two rows.
        # measure() includes the widget margins, so reset them first.
        self._toolbar.set_margin_start(0)
        self._toolbar.set_margin_top(0)
        self._toolbar.set_orientation(Gtk.Orientation.HORIZONTAL)
        self._toolbar.set_visible(True)
        nat_w = self._toolbar.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        if nat_w > area_w - 2 * margin:
            self._toolbar.set_orientation(Gtk.Orientation.VERTICAL)
            nat_w = self._toolbar.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        nat_h = self._toolbar.measure(Gtk.Orientation.VERTICAL, nat_w)[1]

        # 2. Keep clear of the monitor switcher pinned to the top centre
        top_limit = margin
        mon_rect = None
        if self._monitor_bar is not None and self._monitor_bar.get_height() > 0:
            mon_rect = (
                self._monitor_bar.get_allocation().x,
                self._monitor_bar.get_allocation().y,
                self._monitor_bar.get_allocation().width,
                self._monitor_bar.get_allocation().height,
            )

        def _x_for() -> float:
            x = rx  # left-aligned with the selection, like Flameshot
            return max(margin, min(area_w - nat_w - margin, x))

        def _collides(x: float, y: float) -> bool:
            if mon_rect is None:
                return False
            mx, my, mw, mh = mon_rect
            return not (
                x + nat_w < mx or x > mx + mw or y + nat_h < my or y > my + mh
            )

        x = _x_for()
        below_y = ry + rh + gap
        above_y = ry - nat_h - gap
        if below_y + nat_h <= area_h - margin and not _collides(x, below_y):
            y = below_y
        elif above_y >= top_limit and not _collides(x, above_y):
            y = above_y
        else:
            # No room outside: tuck it inside the selection's bottom edge,
            # always fully on screen
            y = min(area_h - nat_h - margin, max(margin, ry + rh - nat_h - gap))

        self._toolbar.set_margin_start(int(round(x)))
        self._toolbar.set_margin_top(int(round(y)))

    def _build_color_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(10)
        box.set_margin_end(10)

        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        for idx, (name, rgba) in enumerate(PALETTE):
            swatch = Gtk.Button()
            swatch.add_css_class("printy-swatch-btn")
            swatch.set_tooltip_text(name)
            _set_a11y_label(swatch, f"Cor {name}")

            dot = Gtk.DrawingArea()
            dot.set_content_width(28)
            dot.set_content_height(28)
            dot.set_draw_func(self._make_swatch_draw_func(rgba))
            swatch.set_child(dot)
            self._swatch_areas.append(dot)

            swatch.connect("clicked", self._on_palette_color_picked, rgba, pop)
            grid.attach(swatch, idx % 4, idx // 4, 1, 1)

        box.append(grid)

        custom_btn = Gtk.Button(label="Cor personalizada...")
        custom_btn.connect("clicked", self._on_custom_color_clicked, pop)
        box.append(custom_btn)

        pop.set_child(box)
        return pop

    def _make_swatch_draw_func(self, rgba: Color):
        def _draw(
            _area: Gtk.DrawingArea, ctx: cairo.Context, width: int, height: int
        ) -> None:
            cx, cy = width / 2.0, height / 2.0
            radius = min(width, height) / 2.0 - 3.0
            r, g, b, a = rgba

            ctx.set_source_rgba(r, g, b, a)
            ctx.arc(cx, cy, radius, 0, 6.2831853)
            ctx.fill()

            is_selected = all(
                abs(self.canvas.color[i] - rgba[i]) < 0.02 for i in range(3)
            )
            if is_selected:
                ctx.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                ctx.set_line_width(2.4)
                ctx.arc(cx, cy, radius + 1.5, 0, 6.2831853)
                ctx.stroke()

                # Contrasting checkmark inside selected swatch
                lum = 0.299 * r + 0.587 * g + 0.114 * b
                if lum > 0.65:
                    ctx.set_source_rgba(0.1, 0.1, 0.12, 1.0)
                else:
                    ctx.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                ctx.set_line_width(2.2)
                ctx.set_line_cap(cairo.LINE_CAP_ROUND)
                ctx.set_line_join(cairo.LINE_JOIN_ROUND)
                ctx.move_to(cx - 4.5, cy)
                ctx.line_to(cx - 1.2, cy + 3.5)
                ctx.line_to(cx + 5.0, cy - 3.5)
                ctx.stroke()
            else:
                ctx.set_source_rgba(1.0, 1.0, 1.0, 0.28)
                ctx.set_line_width(1.4)
                ctx.arc(cx, cy, radius, 0, 6.2831853)
                ctx.stroke()

        return _draw

    def _build_style_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.set_size_request(220, -1)

        stroke_label = Gtk.Label(label="Espessura do traço", xalign=0)
        box.append(stroke_label)
        stroke_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 2, 20, 1)
        stroke_scale.set_value(self.canvas.stroke_width)
        stroke_scale.set_draw_value(True)
        stroke_scale.connect(
            "value-changed", lambda s: setattr(self.canvas, "stroke_width", s.get_value())
        )
        box.append(stroke_scale)

        font_label = Gtk.Label(label="Tamanho do texto (px)", xalign=0)
        box.append(font_label)
        font_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 14, 64, 2)
        font_scale.set_value(self.canvas.font_size)
        font_scale.set_draw_value(True)
        font_scale.connect(
            "value-changed", lambda s: setattr(self.canvas, "font_size", s.get_value())
        )
        box.append(font_scale)

        fill_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        fill_lbl = Gtk.Label(label="Preencher formas", xalign=0, hexpand=True)
        fill_sw = Gtk.Switch()
        fill_sw.set_active(self.canvas.filled)
        fill_sw.connect(
            "notify::active",
            lambda sw, _p: setattr(self.canvas, "filled", sw.get_active()),
        )
        fill_row.append(fill_lbl)
        fill_row.append(fill_sw)
        box.append(fill_row)

        pop.set_child(box)
        return pop

    def _action_start_recording(self) -> None:
        if not self.canvas.has_selection():
            self._show_toast("Selecione primeiro a área da captura.")
            return
        if self._on_start_recording is None:
            self._show_toast("Gravação de tela indisponível.")
            return

        selection_px: Optional[Tuple[float, float, float, float]] = None
        if not self.canvas.fullscreen_mode and self.canvas.selection is not None:
            selection_px = self.canvas.selection

        screenshot_size = (self.canvas.img_w, self.canvas.img_h)
        rec_sys = self._sys_audio_btn.get_active()
        rec_mic = self._mic_audio_btn.get_active()
        active_mon_geom = self._active_monitor_geom
        self.close()
        self._on_start_recording(
            selection_px, screenshot_size, rec_sys, rec_mic, active_mon_geom
        )

    def _make_separator(self) -> Gtk.Box:
        sep = Gtk.Box()
        sep.add_css_class("printy-sep")
        sep.set_valign(Gtk.Align.FILL)
        return sep

    # ------------------------------------------------------------------
    # Tool callbacks (toggle a tool again to return to move/resize)
    # ------------------------------------------------------------------
    def _on_tool_toggled(self, btn: Gtk.ToggleButton, tool: ToolType) -> None:
        if self._updating_ui:
            return
        self._commit_text_entry_if_open()
        if btn.get_active():
            self.canvas.set_tool(tool)  # _sync_ui_state un-checks the other tools
        elif self.canvas.tool == tool:
            self.canvas.set_tool(ToolType.SELECT)

    def _activate_draw_tool(self, tool: ToolType) -> None:
        if not self.canvas.has_selection():
            return
        self._commit_text_entry_if_open()
        self.canvas.set_tool(tool)

    def _refresh_color_indicators(self) -> None:
        self._color_dot.queue_draw()
        for area in self._swatch_areas:
            area.queue_draw()

    def _draw_color_dot(
        self, _area: Gtk.DrawingArea, ctx: cairo.Context, width: int, height: int
    ) -> None:
        r, g, b, a = self.canvas.color
        cx, cy = width / 2.0, height / 2.0
        radius = min(width, height) / 2.0 - 1.0
        ctx.set_source_rgba(r, g, b, a)
        ctx.arc(cx, cy, radius, 0, 6.2831853)
        ctx.fill()
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.85)
        ctx.set_line_width(1.6)
        ctx.arc(cx, cy, radius, 0, 6.2831853)
        ctx.stroke()

    def _on_palette_color_picked(
        self, _btn: Gtk.Button, color: Color, pop: Gtk.Popover
    ) -> None:
        self.canvas.color = color
        self._refresh_color_indicators()
        pop.popdown()

    def _on_custom_color_clicked(self, _btn: Gtk.Button, pop: Gtk.Popover) -> None:
        pop.popdown()
        dialog = Gtk.ColorDialog(title="Escolher cor")
        rgba = Gdk.RGBA()
        rgba.red, rgba.green, rgba.blue, rgba.alpha = self.canvas.color

        def _on_done(src: Gtk.ColorDialog, res: Gio.AsyncResult) -> None:
            try:
                chosen = src.choose_rgba_finish(res)
            except GLib.Error:
                return
            self.canvas.color = (chosen.red, chosen.green, chosen.blue, chosen.alpha)
            self._refresh_color_indicators()

        dialog.choose_rgba(self, rgba, None, _on_done)

    def _sync_ui_state(self) -> None:
        self._updating_ui = True
        try:
            self._undo_btn.set_sensitive(self.canvas.stack.can_undo)
            self._redo_btn.set_sensitive(self.canvas.stack.can_redo)
            self._clear_btn.set_sensitive(bool(self.canvas.stack.items))
            for tool, btn in self._tool_buttons.items():
                btn.set_active(self.canvas.tool == tool)
        finally:
            self._updating_ui = False

    # ------------------------------------------------------------------
    # Inline Text Entry (auto-commits on re-click / tool switch)
    # ------------------------------------------------------------------
    def _open_text_entry(
        self, widget_x: float, widget_y: float, _img_x: float, _img_y: float
    ) -> None:
        # Preserve any text already typed before opening a new box
        self._commit_text_entry_if_open()

        max_x = max(16, self.get_width() - 280)
        max_y = max(32, self.get_height() - 56)
        mx = int(max(16, min(max_x, widget_x)))
        my = int(max(32, min(max_y, widget_y)))

        # Store the exact image coordinates matching where the box is placed
        self._pending_text_img_pos = self.canvas.widget_to_image(float(mx), float(my))

        self._text_entry.set_margin_start(mx)
        self._text_entry.set_margin_top(my)
        self._text_entry.set_text("")
        self._text_entry.set_visible(True)
        self._text_entry.grab_focus()

    def _commit_text_entry_if_open(self) -> None:
        if self._text_entry.get_visible():
            self._commit_text_entry(self._text_entry)

    def _commit_text_entry(self, _entry: Gtk.Entry) -> None:
        text = self._text_entry.get_text()
        if self._pending_text_img_pos is not None and text.strip():
            ix, iy = self._pending_text_img_pos
            self.canvas.add_text_annotation(ix, iy, text)
        self._cancel_text_entry()

    def _cancel_text_entry(self) -> None:
        self._pending_text_img_pos = None
        self._text_entry.set_text("")
        self._text_entry.set_visible(False)

    # ------------------------------------------------------------------
    # Keyboard Shortcuts (CAPTURE phase for reliable Enter & Esc)
    # ------------------------------------------------------------------
    def _popover_is_open(self) -> bool:
        return (
            self._color_popover.get_visible()
            or self._style_popover.get_visible()
            or self._record_popover.get_visible()
        )

    def _on_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        # Handle inline text entry cleanly even if entry lost focus
        if self._text_entry.get_visible():
            if keyval == Gdk.KEY_Escape:
                self._cancel_text_entry()
                return True
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self._commit_text_entry(self._text_entry)
                return True
            focus_w = self.get_focus()
            in_entry = focus_w is not None and (
                focus_w is self._text_entry
                or focus_w.is_ancestor(self._text_entry)
            )
            if not in_entry:
                self._text_entry.grab_focus_without_selecting()
            return False

        if self._popover_is_open():
            if keyval == Gdk.KEY_Escape:
                self._color_popover.popdown()
                self._style_popover.popdown()
                self._record_popover.popdown()
                return True
            return False

        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)

        if keyval == Gdk.KEY_Escape:
            self.close()
            return True

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.canvas.has_selection():
                self._action_copy()
            return True

        # Keyboard nudging of selection box in SELECT mode
        if (
            self.canvas.tool == ToolType.SELECT
            and self.canvas.has_selection()
            and not ctrl
        ):
            step = 10.0 if shift else 2.0
            nudge_map = {
                Gdk.KEY_Left: (-step, 0.0),
                Gdk.KEY_Right: (step, 0.0),
                Gdk.KEY_Up: (0.0, -step),
                Gdk.KEY_Down: (0.0, step),
            }
            if keyval in nudge_map:
                dx, dy = nudge_map[keyval]
                self.canvas.nudge_selection(dx, dy)
                return True

        if ctrl:
            if keyval in (Gdk.KEY_c, Gdk.KEY_C):
                self._action_copy()
                return True
            if keyval in (Gdk.KEY_s, Gdk.KEY_S):
                if shift:
                    self._action_save_as()
                else:
                    self._action_save_quick()
                return True
            if keyval in (Gdk.KEY_z, Gdk.KEY_Z):
                if shift:
                    self.canvas.redo()
                else:
                    self.canvas.undo()
                return True
            if keyval in (Gdk.KEY_y, Gdk.KEY_Y):
                self.canvas.redo()
                return True
            if keyval in (Gdk.KEY_a, Gdk.KEY_A):
                self.canvas.select_all()
                return True
            return False

        lower_key = Gdk.keyval_to_lower(keyval)
        if lower_key == Gdk.KEY_v:
            self._commit_text_entry_if_open()
            self.canvas.set_tool(ToolType.SELECT)
            return True

        shortcut_map = {
            Gdk.KEY_p: ToolType.PENCIL,
            Gdk.KEY_h: ToolType.HIGHLIGHTER,
            Gdk.KEY_l: ToolType.LINE,
            Gdk.KEY_a: ToolType.ARROW,
            Gdk.KEY_r: ToolType.RECTANGLE,
            Gdk.KEY_c: ToolType.ELLIPSE,
            Gdk.KEY_t: ToolType.TEXT,
            Gdk.KEY_b: ToolType.REDACT,
            Gdk.KEY_n: ToolType.NUMBER,
        }
        if lower_key in shortcut_map:
            self._activate_draw_tool(shortcut_map[lower_key])
            return True

        return False

    # ------------------------------------------------------------------
    # Export Actions (Copy / Save / Save As) with safe error handling
    # ------------------------------------------------------------------
    def _action_copy(self) -> None:
        if not self.canvas.has_selection():
            self._show_toast("Selecione primeiro a área da captura.")
            return
        self._commit_text_entry_if_open()
        surface = self.canvas.render_export_surface()

        def _on_copied(ok: bool) -> None:
            if ok:
                send_notification(
                    self.get_application(),
                    "Captura copiada",
                    "Imagem copiada para a área de transferência.",
                )
                self.close()
            else:
                self._show_toast(
                    "Falha ao copiar para a área de transferência. Tente salvar (Ctrl+S)."
                )

        copy_surface_to_clipboard_async(surface, _on_copied, self.get_display())

    def _action_save_quick(self) -> None:
        if not self.canvas.has_selection():
            self._show_toast("Selecione primeiro a área da captura.")
            return
        self._commit_text_entry_if_open()
        surface = self.canvas.render_export_surface()
        try:
            saved_path = save_surface_to_file(surface)
        except OSError as exc:
            self._show_toast(f"Erro ao salvar captura: {exc.strerror or exc}")
            return

        def _on_copied(ok: bool) -> None:
            extra = (
                " e copiada para a área de transferência."
                if ok
                else " (aviso: falha ao copiar para a área de transferência)."
            )
            send_notification(
                self.get_application(),
                "Captura salva",
                f"Salva em {saved_path}{extra}",
            )
            self.close()

        copy_surface_to_clipboard_async(surface, _on_copied, self.get_display())

    def _action_save_as(self) -> None:
        if not self.canvas.has_selection():
            self._show_toast("Selecione primeiro a área da captura.")
            return
        self._commit_text_entry_if_open()
        surface = self.canvas.render_export_surface()

        dialog = Gtk.FileDialog(title="Salvar captura como...")
        dialog.set_initial_name(default_screenshot_filename())
        try:
            initial_dir = Gio.File.new_for_path(str(get_default_screenshots_dir()))
            dialog.set_initial_folder(initial_dir)
        except OSError:
            pass

        png_filter = Gtk.FileFilter()
        png_filter.set_name("Imagem PNG")
        png_filter.add_mime_type("image/png")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(png_filter)
        dialog.set_filters(filters)

        def _write_and_close(target: Path) -> None:
            try:
                saved_path = save_surface_to_file(surface, target)
            except OSError as exc:
                self._show_toast(f"Erro ao salvar arquivo: {exc.strerror or exc}")
                return
            send_notification(
                self.get_application(),
                "Captura salva",
                f"Salva em {saved_path}",
            )
            self.close()

        def _on_saved(src: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = src.save_finish(res)
            except GLib.Error:
                return
            raw_path = gfile.get_path()
            if not raw_path:
                return

            target = Path(raw_path)
            appended_ext = False
            if target.suffix.lower() != ".png":
                target = Path(f"{raw_path}.png")
                appended_ext = True

            # If we appended .png and that file already exists, ask before overwriting
            if appended_ext and target.exists():
                alert = Adw.AlertDialog(
                    heading="Substituir arquivo existente?",
                    body=f"O arquivo \"{target.name}\" já existe. Deseja substituí-lo?",
                )
                alert.add_response("cancel", "Cancelar")
                alert.add_response("replace", "Substituir")
                alert.set_response_appearance(
                    "replace", Adw.ResponseAppearance.DESTRUCTIVE
                )
                alert.set_default_response("cancel")
                alert.set_close_response("cancel")

                def _on_confirm(_dlg: Adw.AlertDialog, response: str) -> None:
                    if response == "replace":
                        _write_and_close(target)

                alert.connect("response", _on_confirm)
                alert.present(self)
                return

            _write_and_close(target)

        dialog.save(self, None, _on_saved)


class RecordingWindow(Adw.ApplicationWindow):
    """Compact floating GNOME-style recording status & Stop pill."""

    def __init__(
        self,
        app: Adw.Application,
        on_stop,
        has_sys_audio: bool = False,
        has_mic: bool = False,
    ) -> None:
        super().__init__(application=app, title="Printy — Gravando")
        self.add_css_class("printy-rec-window")
        self.set_resizable(False)
        self.set_decorated(False)

        self._on_stop = on_stop
        self._start_us = GLib.get_monotonic_time()
        self._stopped = False
        self._timer_id: Optional[int] = None

        pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        pill.add_css_class("printy-rec-pill")
        pill.set_valign(Gtk.Align.CENTER)

        drag_handle = Gtk.WindowHandle()
        drag_handle.set_child(pill)

        dot = Gtk.Box()
        dot.add_css_class("printy-rec-dot")
        dot.set_valign(Gtk.Align.CENTER)
        pill.append(dot)

        self._timer_label = Gtk.Label(label="00:00")
        self._timer_label.add_css_class("printy-rec-timer")
        pill.append(self._timer_label)

        mp4_label = Gtk.Label(label="MP4")
        mp4_label.set_opacity(0.65)
        pill.append(mp4_label)

        if has_sys_audio:
            spk = Gtk.Image.new_from_icon_name("audio-speakers-symbolic")
            spk.set_tooltip_text("Gravando som do sistema")
            spk.set_opacity(0.85)
            pill.append(spk)

        if has_mic:
            mic = Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic")
            mic.set_tooltip_text("Gravando microfone")
            mic.set_opacity(0.85)
            pill.append(mic)

        self._stop_btn = Gtk.Button()
        self._stop_btn.add_css_class("printy-rec-stop-btn")
        self._stop_btn.set_tooltip_text("Parar gravação e salvar MP4 (Esc)")
        _set_a11y_label(self._stop_btn, "Parar gravação")
        stop_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        stop_box.append(Gtk.Image.new_from_icon_name("media-playback-stop-symbolic"))
        stop_box.append(Gtk.Label(label="Parar"))
        self._stop_btn.set_child(stop_box)
        self._stop_btn.connect("clicked", lambda _b: self._trigger_stop())
        pill.append(self._stop_btn)

        self.set_content(drag_handle)
        self.connect("close-request", self._on_close_request)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        self._timer_id = GLib.timeout_add(250, self._tick)

    def _tick(self) -> bool:
        elapsed_sec = int((GLib.get_monotonic_time() - self._start_us) // 1_000_000)
        mins, secs = divmod(max(0, elapsed_sec), 60)
        self._timer_label.set_text(f"{mins:02d}:{secs:02d}")
        return GLib.SOURCE_CONTINUE

    def _on_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        _state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            self._trigger_stop()
            return True
        return False

    def _trigger_stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._stop_btn.set_sensitive(False)
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        self._on_stop()

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        if not self._stopped:
            self._trigger_stop()
            return True  # Wait for recorder EOS finalization before closing
        return False
