"""Clipboard copy, PNG saving, and desktop notifications for Printy."""

from __future__ import annotations

import datetime
import io
import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional

import cairo
import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib


def surface_to_png_bytes(surface: cairo.ImageSurface) -> bytes:
    """Serialize a Cairo ImageSurface to PNG bytes."""
    buf = io.BytesIO()
    surface.write_to_png(buf)
    return buf.getvalue()


def _try_wl_copy(png_bytes: bytes) -> bool:
    """Attempt to copy PNG bytes via wl-copy and verify it did not exit with an error."""
    wl_copy = shutil.which("wl-copy")
    if not wl_copy or not os.environ.get("WAYLAND_DISPLAY"):
        return False

    try:
        proc = subprocess.Popen(
            [wl_copy, "--type", "image/png"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        assert proc.stdin is not None
        proc.stdin.write(png_bytes)
        proc.stdin.close()

        # wl-copy forks a background daemon and exits with code 0 within milliseconds.
        # If it is still blocked after 1.5s, treat it as hung and fall back to Gdk.Clipboard.
        try:
            rc = proc.wait(timeout=1.5)
            return rc == 0
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return False
    except OSError:
        return False


def copy_surface_to_clipboard_async(
    surface: cairo.ImageSurface,
    on_done: Callable[[bool], None],
    display: Optional[Gdk.Display] = None,
) -> None:
    """Copy a Cairo ImageSurface as PNG to the clipboard reliably before closing.

    1. Tries `wl-copy` on Wayland (verifying exit status).
    2. Falls back to `Gdk.Clipboard.set_content` + `store_async` so the clipboard
       manager persists the image before Printy exits.
    """
    png_bytes = surface_to_png_bytes(surface)

    if _try_wl_copy(png_bytes):
        GLib.idle_add(lambda: (on_done(True), GLib.SOURCE_REMOVE)[1])
        return

    target_display = display or Gdk.Display.get_default()
    if target_display is None:
        GLib.idle_add(lambda: (on_done(False), GLib.SOURCE_REMOVE)[1])
        return

    clipboard = target_display.get_clipboard()
    gbytes = GLib.Bytes.new(png_bytes)
    provider = Gdk.ContentProvider.new_for_bytes("image/png", gbytes)
    if not clipboard.set_content(provider):
        GLib.idle_add(lambda: (on_done(False), GLib.SOURCE_REMOVE)[1])
        return

    def _on_stored(src: Gdk.Clipboard, res: Gio.AsyncResult) -> None:
        try:
            ok = src.store_finish(res)
        except GLib.Error:
            ok = False
        on_done(bool(ok))

    clipboard.store_async(GLib.PRIORITY_DEFAULT, None, _on_stored)


def get_default_screenshots_dir() -> Path:
    """Return the GNOME standard Screenshots directory (localized if applicable)."""
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    base = Path(pictures) if pictures else (Path.home() / "Pictures")

    for candidate in ("Capturas de tela", "Screenshots"):
        p = base / candidate
        if p.exists():
            return p

    lang = os.environ.get("LANG", "")
    folder_name = "Capturas de tela" if lang.startswith("pt") else "Screenshots"
    target = base / folder_name
    target.mkdir(parents=True, exist_ok=True)
    return target


def default_screenshot_filename() -> str:
    now = datetime.datetime.now()
    return now.strftime("Printy_%Y-%m-%d_%H-%M-%S.png")


def save_surface_to_file(
    surface: cairo.ImageSurface, path: Optional[Path] = None
) -> Path:
    """Write a Cairo ImageSurface to a PNG file and return its path."""
    if path is None:
        target_dir = get_default_screenshots_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / default_screenshot_filename()
    else:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

    surface.write_to_png(str(path))
    return path


def send_notification(
    app: Optional[Gio.Application],
    title: str,
    body: str,
) -> None:
    """Send a desktop notification via Gio.Application or notify-send fallback."""
    if app is not None:
        try:
            notif = Gio.Notification.new(title)
            notif.set_body(body)
            app.send_notification("printy-action", notif)
            return
        except Exception:  # noqa: BLE001
            pass

    notify_send = shutil.which("notify-send")
    if notify_send:
        try:
            subprocess.Popen(
                [notify_send, "-a", "Printy", title, body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            pass
