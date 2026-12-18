"""Entry point and GTK4/Adwaita Application for Printy."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Tuple

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk

from . import __app_id__, __app_name__, __version__
from .capture import capture_screen_async, load_image_surface
from .clipboard import send_notification
from .recorder import ScreenRecorder
from .shortcut import restore_default_shortcut, setup_print_shortcut
from .window import PrintyWindow, RecordingWindow


class PrintyApp(Adw.Application):
    """Main Libadwaita application."""

    def __init__(
        self,
        image_path: Optional[str] = None,
        delay_ms: int = 0,
    ) -> None:
        super().__init__(
            application_id=__app_id__,
            flags=Gio.ApplicationFlags.NON_UNIQUE,
        )
        self._image_path = image_path
        self._delay_ms = delay_ms
        self._window: Optional[PrintyWindow] = None
        self._rec_window: Optional[RecordingWindow] = None
        self._recorder: Optional[ScreenRecorder] = None

    def do_activate(self) -> None:
        Gtk.Window.set_default_icon_name("printy")
        style_mgr = Adw.StyleManager.get_default()
        style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)

        # Hold application alive while async portal capture runs
        self.hold()

        if self._image_path:
            try:
                surface = load_image_surface(self._image_path)
            except Exception as exc:  # noqa: BLE001
                self._on_capture_error(f"Não foi possível abrir a imagem: {exc}")
                return
            self._show_window(surface)
        else:
            capture_screen_async(
                on_success=self._show_window,
                on_error=self._on_capture_error,
                on_cancel=self._on_capture_cancelled,
                delay_ms=self._delay_ms,
            )

    def _show_window(self, surface: cairo.ImageSurface) -> None:
        self._window = PrintyWindow(
            self,
            surface,
            on_start_recording=self._start_recording,
            crop_to_active_monitor=(self._image_path is None),
        )
        self._window.connect("close-request", self._on_window_closed)
        self._window.present()
        self.release()

    def _on_window_closed(self, _win: PrintyWindow) -> bool:
        self._window = None
        return False

    def _start_recording(
        self,
        selection_px: Optional[Tuple[float, float, float, float]],
        screenshot_size: Optional[Tuple[float, float]],
        record_system_audio: bool,
        record_mic: bool,
        active_monitor_geom: Optional[Tuple[int, int, int, int]] = None,
    ) -> None:
        # Hold app alive during ScreenCast negotiation & recording
        self.hold()
        self._recorder = ScreenRecorder()

        def _on_started(_path: Path) -> None:
            if self._recorder is not None and self._recorder._audio_warning:
                send_notification(
                    self,
                    "Printy — Aviso na gravação",
                    self._recorder._audio_warning,
                )
            self._rec_window = RecordingWindow(
                self,
                on_stop=self._stop_recording,
                has_sys_audio=record_system_audio,
                has_mic=record_mic,
            )
            self._rec_window.present()

        def _on_error(msg: str) -> None:
            print(f"[Printy] {msg}", file=sys.stderr)
            send_notification(self, "Printy — Erro na gravação", msg)
            self._recorder = None
            self.release()
            self.quit()

        def _on_cancel() -> None:
            self._recorder = None
            self.release()
            self.quit()

        self._recorder.start_async(
            selection_px=selection_px,
            screenshot_size=screenshot_size,
            record_system_audio=record_system_audio,
            record_mic=record_mic,
            on_started=_on_started,
            on_error=_on_error,
            on_cancel=_on_cancel,
            active_monitor_geom=active_monitor_geom,
        )

    def _stop_recording(self) -> None:
        if self._recorder is None:
            if self._rec_window is not None:
                self._rec_window.destroy()
                self._rec_window = None
            self.release()
            self.quit()
            return

        def _on_finished(out_path: Optional[Path], error: Optional[str]) -> None:
            if self._rec_window is not None:
                self._rec_window.destroy()
                self._rec_window = None
            self._recorder = None

            if error:
                print(f"[Printy] {error}", file=sys.stderr)
                send_notification(self, "Printy — Erro na gravação", error)
            elif out_path is not None:
                send_notification(
                    self,
                    "Gravação MP4 salva",
                    f"Salva em {out_path}",
                )

            self.release()
            self.quit()

        self._recorder.stop_async(_on_finished)

    def _on_capture_cancelled(self) -> None:
        self.release()
        self.quit()

    def _on_capture_error(self, message: str) -> None:
        print(f"[Printy] {message}", file=sys.stderr)
        send_notification(self, "Printy — Erro na captura", message)
        self.release()
        self.quit()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="printy",
        description="Printy — Captura e gravação de tela com UI do GNOME e anotações estilo Flameshot.",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"{__app_name__} {__version__}",
    )
    parser.add_argument(
        "-d",
        "--delay",
        type=int,
        default=0,
        metavar="MS",
        help="Atraso em milissegundos antes de capturar a tela.",
    )
    parser.add_argument(
        "-i",
        "--image",
        type=str,
        default=None,
        metavar="ARQUIVO",
        help="Abrir uma imagem existente para anotar em vez de capturar a tela.",
    )
    parser.add_argument(
        "--setup-shortcut",
        action="store_true",
        help="Configurar a tecla Print do GNOME para abrir o Printy.",
    )
    parser.add_argument(
        "--restore-shortcut",
        action="store_true",
        help="Restaurar o atalho anterior da tecla Print no GNOME.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.setup_shortcut:
        try:
            msg = setup_print_shortcut("printy")
            print(msg)
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"Erro ao configurar atalho Print: {exc}", file=sys.stderr)
            return 1

    if args.restore_shortcut:
        try:
            msg = restore_default_shortcut()
            print(msg)
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"Erro ao restaurar atalho Print: {exc}", file=sys.stderr)
            return 1

    app = PrintyApp(image_path=args.image, delay_ms=args.delay)
    return app.run(None)


if __name__ == "__main__":
    raise SystemExit(main())
