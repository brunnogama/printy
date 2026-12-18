"""Screen capture backend for GNOME Wayland (xdg-desktop-portal + fallbacks)."""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional

import cairo
import gi

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib


PORTAL_TIMEOUT_SECONDS = 60


def pixbuf_to_cairo_surface(pixbuf: GdkPixbuf.Pixbuf) -> cairo.ImageSurface:
    """Convert a GdkPixbuf into a Cairo ARGB32 ImageSurface."""
    width = pixbuf.get_width()
    height = pixbuf.get_height()
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    Gdk.cairo_set_source_pixbuf(ctx, pixbuf, 0, 0)
    ctx.paint()
    surface.flush()
    return surface


def load_image_surface(path: str) -> cairo.ImageSurface:
    """Load an image file from disk into a Cairo ImageSurface."""
    pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
    return pixbuf_to_cairo_surface(pixbuf)


def crop_surface_to_monitor(
    surface: cairo.ImageSurface,
    monitors_geoms: list[tuple[int, int, int, int]],
    active_geom: tuple[int, int, int, int],
) -> tuple[cairo.ImageSurface, tuple[int, int]]:
    """Crop a multi-monitor stitched screenshot to the active monitor (where the mouse is).

    Returns (cropped_surface, (offset_x_px, offset_y_px)).
    If there is only one monitor or geometry doesn't span multiple monitors,
    returns (surface, (0, 0)) unchanged.
    """
    if len(monitors_geoms) <= 1:
        return surface, (0, 0)

    min_x = min(m[0] for m in monitors_geoms)
    min_y = min(m[1] for m in monitors_geoms)
    max_x = max(m[0] + m[2] for m in monitors_geoms)
    max_y = max(m[1] + m[3] for m in monitors_geoms)
    virt_w = max_x - min_x
    virt_h = max_y - min_y
    if virt_w <= 0 or virt_h <= 0:
        return surface, (0, 0)

    img_w = surface.get_width()
    img_h = surface.get_height()
    ax, ay, aw, ah = active_geom

    # If the screenshot already matches just the active monitor's aspect/size, don't re-crop
    if abs(img_w - aw) <= 2 and abs(img_h - ah) <= 2:
        return surface, (0, 0)

    scale_x = img_w / float(virt_w)
    scale_y = img_h / float(virt_h)

    cx = max(0, min(img_w - 1, int(round((ax - min_x) * scale_x))))
    cy = max(0, min(img_h - 1, int(round((ay - min_y) * scale_y))))
    cw = max(1, min(img_w - cx, int(round(aw * scale_x))))
    ch = max(1, min(img_h - cy, int(round(ah * scale_y))))

    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, cw, ch)
    ctx = cairo.Context(out)
    ctx.set_source_surface(surface, -cx, -cy)
    ctx.paint()
    out.flush()
    return out, (cx, cy)


def _is_safe_portal_temp_path(path: str) -> bool:
    """Only allow unlinking files inside expected portal screenshot directories."""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False

    allowed_roots: list[Path] = [Path(tempfile.gettempdir()).resolve()]
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    if pictures:
        allowed_roots.append(Path(pictures).resolve())
    for env_var in ("XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        val = os.environ.get(env_var)
        if val:
            allowed_roots.append(Path(val).resolve())

    return any(
        resolved.is_relative_to(root) and resolved != root for root in allowed_roots
    )


def capture_screen_async(
    on_success: Callable[[cairo.ImageSurface], None],
    on_error: Callable[[str], None],
    on_cancel: Optional[Callable[[], None]] = None,
    delay_ms: int = 0,
) -> None:
    """Capture the full screen asynchronously and invoke on_success(surface).

    Uses org.freedesktop.portal.Screenshot (Wayland-native on GNOME) with
    a fallback to `grim` if running on a wlroots compositor.
    """

    def _start() -> bool:
        _capture_via_portal(on_success, on_error, on_cancel)
        return GLib.SOURCE_REMOVE

    if delay_ms > 0:
        GLib.timeout_add(delay_ms, _start)
    else:
        GLib.idle_add(_start)


def _capture_via_portal(
    on_success: Callable[[cairo.ImageSurface], None],
    on_error: Callable[[str], None],
    on_cancel: Optional[Callable[[], None]],
) -> None:
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as err:
        _fallback_capture(
            on_success, on_error, f"Falha ao conectar ao D-Bus: {err.message}"
        )
        return

    unique_name = bus.get_unique_name()
    if not unique_name:
        _fallback_capture(on_success, on_error, "Nome único D-Bus indisponível.")
        return

    # Resolve the actual bus owner of org.freedesktop.portal.Desktop so we can
    # verify the sender of the Response signal.
    expected_portal_owner: Optional[str] = None
    try:
        owner_res = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetNameOwner",
            GLib.Variant("(s)", ("org.freedesktop.portal.Desktop",)),
            GLib.VariantType("(s)"),
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        )
        expected_portal_owner = owner_res.unpack()[0]
    except GLib.Error:
        expected_portal_owner = None

    sender = unique_name.lstrip(":").replace(".", "_")
    token = f"printy_{secrets.token_hex(8)}"
    request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    sub_id_holder: list[Optional[int]] = [None]
    timeout_id_holder: list[Optional[int]] = [None]
    finished = [False]

    def _cleanup() -> None:
        if sub_id_holder[0] is not None:
            bus.signal_unsubscribe(sub_id_holder[0])
            sub_id_holder[0] = None
        if timeout_id_holder[0] is not None:
            GLib.source_remove(timeout_id_holder[0])
            timeout_id_holder[0] = None

    def _on_timeout() -> bool:
        if not finished[0]:
            finished[0] = True
            timeout_id_holder[0] = None
            _cleanup()
            on_error("Tempo esgotado aguardando resposta do portal de captura.")
        return GLib.SOURCE_REMOVE

    def _on_response(
        _conn: Gio.DBusConnection,
        msg_sender: str,
        _object_path: str,
        _interface: str,
        _signal: str,
        parameters: GLib.Variant,
    ) -> None:
        if finished[0]:
            return
        if expected_portal_owner and msg_sender != expected_portal_owner:
            return
        finished[0] = True
        _cleanup()

        response_code, results = parameters.unpack()
        if response_code == 1:
            # User explicitly cancelled the portal dialog — not an error
            if on_cancel is not None:
                on_cancel()
            return
        if response_code != 0:
            on_error("Captura negada ou encerrada pelo portal do sistema.")
            return

        uri = results.get("uri")
        if not uri:
            on_error("O portal de captura não retornou o arquivo de imagem.")
            return

        gfile = Gio.File.new_for_uri(uri)
        path = gfile.get_path()
        if not path or not os.path.exists(path):
            on_error(f"Arquivo de captura não encontrado: {uri}")
            return

        try:
            surface = load_image_surface(path)
        except Exception as exc:  # noqa: BLE001
            on_error(f"Erro ao carregar a captura: {exc}")
            return
        finally:
            if _is_safe_portal_temp_path(path):
                try:
                    os.unlink(path)
                except OSError:
                    pass

        on_success(surface)

    sub_id_holder[0] = bus.signal_subscribe(
        "org.freedesktop.portal.Desktop",
        "org.freedesktop.portal.Request",
        "Response",
        request_path,
        None,
        Gio.DBusSignalFlags.NO_MATCH_RULE,
        _on_response,
    )
    timeout_id_holder[0] = GLib.timeout_add_seconds(
        PORTAL_TIMEOUT_SECONDS, _on_timeout
    )

    options = {
        "handle_token": GLib.Variant("s", token),
        "interactive": GLib.Variant("b", False),
        "modal": GLib.Variant("b", False),
    }

    def _on_call_done(
        source: Gio.DBusConnection, res: Gio.AsyncResult
    ) -> None:
        try:
            source.call_finish(res)
        except GLib.Error as err:
            if not finished[0]:
                finished[0] = True
                _cleanup()
                _fallback_capture(
                    on_success,
                    on_error,
                    f"Portal Screenshot indisponível: {err.message}",
                )

    bus.call(
        "org.freedesktop.portal.Desktop",
        "/org/freedesktop/portal/desktop",
        "org.freedesktop.portal.Screenshot",
        "Screenshot",
        GLib.Variant("(sa{sv})", ("", options)),
        GLib.VariantType("(o)"),
        Gio.DBusCallFlags.NONE,
        15000,
        None,
        _on_call_done,
    )


def _fallback_capture(
    on_success: Callable[[cairo.ImageSurface], None],
    on_error: Callable[[str], None],
    portal_reason: str,
) -> None:
    """Fallback to `grim` if running on a wlroots Wayland compositor."""
    grim_bin = shutil.which("grim")
    if not grim_bin:
        on_error(portal_reason)
        return

    fd, tmp_path = tempfile.mkstemp(prefix="printy_", suffix=".png")
    os.close(fd)
    try:
        subprocess.run([grim_bin, tmp_path], check=True, timeout=10)
        surface = load_image_surface(tmp_path)
    except Exception as exc:  # noqa: BLE001
        on_error(f"{portal_reason} | Fallback grim falhou: {exc}")
        return
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    on_success(surface)
