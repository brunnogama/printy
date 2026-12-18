"""Wayland ScreenCast + PipeWire/GStreamer MP4 recorder with audio for Printy."""

from __future__ import annotations

import datetime
import os
import secrets
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gio, GLib, Gst

Gst.init(None)

PORTAL_TIMEOUT_SECONDS = 60


@dataclass
class CropRegion:
    """Crop margins in pixels (relative to stream dimensions)."""

    left: int = 0
    right: int = 0
    top: int = 0
    bottom: int = 0

    def is_empty(self) -> bool:
        return (
            self.left <= 0
            and self.right <= 0
            and self.top <= 0
            and self.bottom <= 0
        )


def get_default_videos_dir() -> Path:
    """Return the GNOME standard Screencasts directory inside Videos."""
    videos = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS)
    base = Path(videos) if videos else (Path.home() / "Videos")

    for candidate in ("Gravações de tela", "Screencasts"):
        p = base / candidate
        if p.exists():
            return p

    lang = os.environ.get("LANG", "")
    folder_name = "Gravações de tela" if lang.startswith("pt") else "Screencasts"
    target = base / folder_name
    target.mkdir(parents=True, exist_ok=True)
    return target


def default_recording_filename() -> str:
    now = datetime.datetime.now()
    return now.strftime("Printy_%Y-%m-%d_%H-%M-%S.mp4")


def detect_audio_devices() -> Tuple[Optional[str], Optional[str]]:
    """Return (system_monitor_source, microphone_source) via pactl (PipeWire-Pulse)."""
    pactl = shutil.which("pactl")
    if not pactl:
        return None, None

    def _run_pactl(arg: str) -> Optional[str]:
        try:
            res = subprocess.run(
                [pactl, arg], check=True, capture_output=True, text=True, timeout=3
            )
            val = res.stdout.strip()
            return val if val else None
        except (subprocess.SubprocessError, OSError):
            return None

    sink = _run_pactl("get-default-sink")
    source = _run_pactl("get-default-source")
    monitor = f"{sink}.monitor" if sink else None
    # Avoid duplicating monitor if default source is already a monitor
    mic = source if (source and not source.endswith(".monitor")) else None
    return monitor, mic


def select_video_encoder() -> Optional[str]:
    """Pick the best available H.264/MP4-compatible GStreamer video encoder."""
    candidates = [
        (
            "x264enc",
            "x264enc speed-preset=veryfast tune=zerolatency bitrate=6000 ! h264parse",
        ),
        (
            "openh264enc",
            "openh264enc bitrate=6000000 complexity=low ! h264parse",
        ),
        (
            "vah264enc",
            "vah264enc bitrate=6000 ! h264parse",
        ),
        (
            "avenc_mpeg4",
            "avenc_mpeg4 bitrate=6000000",
        ),
    ]
    for factory_name, snippet in candidates:
        if Gst.ElementFactory.find(factory_name) is not None:
            return snippet
    return None


def select_audio_encoder() -> Optional[str]:
    """Pick the best available AAC/MP4-compatible GStreamer audio encoder."""
    candidates = [
        ("fdkaacenc", "fdkaacenc bitrate=128000 ! aacparse"),
        ("avenc_aac", "avenc_aac bitrate=128000 ! aacparse"),
        ("opusenc", "opusenc bitrate=128000"),
    ]
    for factory_name, snippet in candidates:
        if Gst.ElementFactory.find(factory_name) is not None:
            return snippet
    return None


def compute_crop_for_stream(
    stream_w: int,
    stream_h: int,
    selection_px: Optional[Tuple[float, float, float, float]],
    screenshot_size: Optional[Tuple[float, float]] = None,
    stream_pos: Optional[Tuple[int, int]] = None,
    active_monitor_geom: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[CropRegion, Optional[str]]:
    """Compute even-pixel videocrop margins for the chosen ScreenCast monitor.

    Verifies that the portal-selected monitor matches the monitor where the user
    drew the selection (comparing both position and geometry) so identical-resolution
    monitors never silently crop the wrong screen.
    """
    if selection_px is None or stream_w <= 0 or stream_h <= 0:
        return CropRegion(), None

    rx, ry, rw, rh = selection_px
    img_w, img_h = screenshot_size or (float(stream_w), float(stream_h))

    # If we know the active monitor's logical position and the portal reports
    # the chosen stream's logical position, verify they are the SAME monitor!
    if active_monitor_geom is not None and stream_pos is not None:
        ax, ay, _aw, _ah = active_monitor_geom
        sx_pos, sy_pos = stream_pos
        if abs(sx_pos - ax) > 2 or abs(sy_pos - ay) > 2:
            return (
                CropRegion(),
                "O monitor escolhido no seletor é diferente do monitor da seleção; "
                "gravando o monitor escolhido inteiro.",
            )
        # Same monitor: scale selection from screenshot pixels to stream pixels
        scale_x = stream_w / max(1.0, img_w)
        scale_y = stream_h / max(1.0, img_h)
        local_x = rx * scale_x
        local_y = ry * scale_y
        local_w = rw * scale_x
        local_h = rh * scale_y
    elif abs(img_w - stream_w) <= 2 and abs(img_h - stream_h) <= 2:
        local_x, local_y, local_w, local_h = rx, ry, rw, rh
    elif stream_pos is not None and active_monitor_geom is None:
        # Uncropped multi-monitor screenshot fallback
        mx, my = float(stream_pos[0]), float(stream_pos[1])
        x1 = max(mx, rx)
        y1 = max(my, ry)
        x2 = min(mx + stream_w, rx + rw)
        y2 = min(my + stream_h, ry + rh)
        if (x2 - x1) < 16 or (y2 - y1) < 16:
            return (
                CropRegion(),
                "A seleção não corresponde ao monitor escolhido; gravando o monitor inteiro.",
            )
        local_x, local_y, local_w, local_h = x1 - mx, y1 - my, x2 - x1, y2 - y1
    else:
        return (
            CropRegion(),
            "Múltiplos monitores detectados sem confirmação da posição do stream; "
            "gravando o monitor escolhido inteiro.",
        )

    left = max(0, int(round(local_x)))
    top = max(0, int(round(local_y)))
    crop_w = max(16, int(round(local_w)))
    crop_h = max(16, int(round(local_h)))

    # Align to even pixels for YUV420 H.264 compatibility
    left -= left % 2
    top -= top % 2
    crop_w = min(stream_w - left, crop_w - (crop_w % 2))
    crop_h = min(stream_h - top, crop_h - (crop_h % 2))

    right = max(0, stream_w - (left + crop_w))
    bottom = max(0, stream_h - (top + crop_h))
    return CropRegion(left=left, right=right, top=top, bottom=bottom), None


def _escape_gst_str(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"')


def build_pipeline_description(
    pw_fd: int,
    node_id: int,
    output_path: Path,
    crop: Optional[CropRegion] = None,
    audio_sources: Optional[list[str]] = None,
) -> str:
    """Construct the GStreamer pipeline string for PipeWire video + audio -> MP4."""
    v_enc = select_video_encoder()
    if not v_enc:
        raise RuntimeError(
            "Nenhum codificador de vídeo MP4/H.264 disponível no GStreamer "
            "(instale gstreamer1-plugin-openh264 ou x264)."
        )

    escaped_path = _escape_gst_str(str(output_path))
    # Fragmented MP4 writes moof every 1s so the file stays playable even on crash/timeout
    mux = f'mp4mux name=mux fragment-duration=1000 ! filesink location="{escaped_path}"'

    crop_stage = ""
    if crop and not crop.is_empty():
        crop_stage = (
            f" ! videocrop left={crop.left} right={crop.right} "
            f"top={crop.top} bottom={crop.bottom}"
        )

    video_branch = (
        f"pipewiresrc fd={pw_fd} path={node_id} do-timestamp=true keepalive-time=1000 "
        f"! videorate ! video/x-raw,framerate=30/1 "
        f"! videoconvert{crop_stage} "
        f"! video/x-raw,format=I420 "
        f"! queue max-size-buffers=0 max-size-time=0 max-size-bytes=0 "
        f"! {v_enc} ! queue ! mux."
    )

    parts = [mux, video_branch]

    valid_sources = [s for s in (audio_sources or []) if s]
    if valid_sources and Gst.ElementFactory.find("pulsesrc") is not None:
        a_enc = select_audio_encoder()
        if a_enc:
            if len(valid_sources) == 1:
                dev = _escape_gst_str(valid_sources[0])
                audio_branch = (
                    f'pulsesrc device="{dev}" do-timestamp=true '
                    f"! audio/x-raw,channels=2,rate=48000 "
                    f"! audioconvert ! audioresample "
                    f"! queue max-size-buffers=0 max-size-time=0 max-size-bytes=0 "
                    f"! {a_enc} ! queue ! mux."
                )
                parts.append(audio_branch)
            else:
                mixer_branch = (
                    f"audiomixer name=amix "
                    f"! audioconvert ! audioresample "
                    f"! queue max-size-buffers=0 max-size-time=0 max-size-bytes=0 "
                    f"! {a_enc} ! queue ! mux."
                )
                parts.append(mixer_branch)
                for src_dev in valid_sources:
                    dev = _escape_gst_str(src_dev)
                    parts.append(
                        f'pulsesrc device="{dev}" do-timestamp=true '
                        f"! audio/x-raw,channels=2,rate=48000 "
                        f"! audioconvert ! audioresample ! queue ! amix."
                    )

    return " ".join(parts)


class ScreenRecorder:
    """Manages an xdg-desktop-portal ScreenCast session and GStreamer MP4 pipeline."""

    def __init__(self) -> None:
        self._bus: Optional[Gio.DBusConnection] = None
        self._portal_owner: Optional[str] = None
        self._session_handle: Optional[str] = None
        self._pw_fd: Optional[int] = None
        self._pipeline: Optional[Gst.Pipeline] = None
        self._bus_watch_id: Optional[int] = None
        self._stop_timeout_id: Optional[int] = None
        self._output_path: Optional[Path] = None
        self._audio_warning: Optional[str] = None
        self._stopping = False
        self._on_finished_cb: Optional[Callable[[Optional[Path], Optional[str]], None]] = None

    @property
    def output_path(self) -> Optional[Path]:
        return self._output_path

    @property
    def is_recording(self) -> bool:
        return self._pipeline is not None and not self._stopping

    def start_async(
        self,
        selection_px: Optional[Tuple[float, float, float, float]],
        screenshot_size: Optional[Tuple[float, float]],
        record_system_audio: bool,
        record_mic: bool,
        on_started: Callable[[Path], None],
        on_error: Callable[[str], None],
        on_cancel: Callable[[], None],
        active_monitor_geom: Optional[Tuple[int, int, int, int]] = None,
    ) -> None:
        """Negotiate xdg-desktop-portal ScreenCast and start recording to MP4."""
        if Gst.ElementFactory.find("pipewiresrc") is None:
            on_error(
                "Plugin GStreamer 'pipewiresrc' não encontrado. "
                "Instale pipewire-gstreamer."
            )
            return

        if select_video_encoder() is None:
            on_error(
                "Nenhum codificador H.264/MP4 encontrado no GStreamer. "
                "Instale gstreamer1-plugin-openh264."
            )
            return

        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            owner_res = self._bus.call_sync(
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
            self._portal_owner = owner_res.unpack()[0]
        except GLib.Error as exc:
            on_error(f"Portal ScreenCast indisponível: {exc.message}")
            return

        audio_sources: list[str] = []
        audio_warnings: list[str] = []
        if record_system_audio or record_mic:
            if Gst.ElementFactory.find("pulsesrc") is None:
                audio_warnings.append("plugin GStreamer 'pulsesrc' indisponível")
            elif select_audio_encoder() is None:
                audio_warnings.append("nenhum codificador de áudio AAC/MP4 disponível")
            else:
                sys_mon, mic_src = detect_audio_devices()
                if record_system_audio:
                    if sys_mon:
                        audio_sources.append(sys_mon)
                    else:
                        audio_warnings.append("saída de áudio do sistema não detectada")
                if record_mic:
                    if mic_src:
                        audio_sources.append(mic_src)
                    else:
                        audio_warnings.append("microfone não detectado")

        self._audio_warning = (
            "Gravação sem áudio completo (" + "; ".join(audio_warnings) + ")."
            if audio_warnings
            else None
        )

        self._active_monitor_geom = active_monitor_geom
        self._step_create_session(
            selection_px=selection_px,
            screenshot_size=screenshot_size,
            audio_sources=audio_sources,
            on_started=on_started,
            on_error=on_error,
            on_cancel=on_cancel,
        )

    def _portal_request(
        self,
        method: str,
        params: GLib.Variant,
        token: str,
        on_response: Callable[[int, dict], None],
        on_error: Callable[[str], None],
    ) -> None:
        assert self._bus is not None
        unique = self._bus.get_unique_name()
        if not unique:
            on_error("Nome D-Bus indisponível.")
            return
        sender = unique.lstrip(":").replace(".", "_")
        req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

        sub_id: list[Optional[int]] = [None]
        timeout_id: list[Optional[int]] = [None]
        done = [False]

        def _cleanup() -> None:
            if sub_id[0] is not None:
                self._bus.signal_unsubscribe(sub_id[0])
                sub_id[0] = None
            if timeout_id[0] is not None:
                GLib.source_remove(timeout_id[0])
                timeout_id[0] = None

        def _on_timeout() -> bool:
            if not done[0]:
                done[0] = True
                timeout_id[0] = None
                _cleanup()
                on_error("Tempo esgotado aguardando o portal ScreenCast.")
            return GLib.SOURCE_REMOVE

        def _cb(
            _conn: Gio.DBusConnection,
            msg_sender: str,
            _path: str,
            _iface: str,
            _sig: str,
            parameters: GLib.Variant,
        ) -> None:
            if done[0]:
                return
            if self._portal_owner and msg_sender != self._portal_owner:
                return
            done[0] = True
            _cleanup()
            code, results = parameters.unpack()
            on_response(code, results)

        sub_id[0] = self._bus.signal_subscribe(
            "org.freedesktop.portal.Desktop",
            "org.freedesktop.portal.Request",
            "Response",
            req_path,
            None,
            Gio.DBusSignalFlags.NO_MATCH_RULE,
            _cb,
        )
        timeout_id[0] = GLib.timeout_add_seconds(PORTAL_TIMEOUT_SECONDS, _on_timeout)

        def _call_done(src: Gio.DBusConnection, res: Gio.AsyncResult) -> None:
            try:
                src.call_finish(res)
            except GLib.Error as err:
                if not done[0]:
                    done[0] = True
                    _cleanup()
                    on_error(f"ScreenCast.{method} falhou: {err.message}")

        self._bus.call(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.ScreenCast",
            method,
            params,
            GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE,
            15000,
            None,
            _call_done,
        )

    def _step_create_session(
        self,
        selection_px: Optional[Tuple[float, float, float, float]],
        screenshot_size: Optional[Tuple[float, float]],
        audio_sources: list[str],
        on_started: Callable[[Path], None],
        on_error: Callable[[str], None],
        on_cancel: Callable[[], None],
    ) -> None:
        token = f"printy_sc_{secrets.token_hex(6)}"
        session_token = f"printy_sess_{secrets.token_hex(6)}"
        options = {
            "handle_token": GLib.Variant("s", token),
            "session_handle_token": GLib.Variant("s", session_token),
        }

        def _on_created(code: int, results: dict) -> None:
            if code == 1:
                on_cancel()
                return
            if code != 0 or "session_handle" not in results:
                on_error("Não foi possível criar sessão de gravação ScreenCast.")
                return
            self._session_handle = str(results["session_handle"])
            self._step_select_sources(
                selection_px, screenshot_size, audio_sources, on_started, on_error, on_cancel
            )

        self._portal_request(
            "CreateSession",
            GLib.Variant("(a{sv})", (options,)),
            token,
            _on_created,
            on_error,
        )

    def _step_select_sources(
        self,
        selection_px: Optional[Tuple[float, float, float, float]],
        screenshot_size: Optional[Tuple[float, float]],
        audio_sources: list[str],
        on_started: Callable[[Path], None],
        on_error: Callable[[str], None],
        on_cancel: Callable[[], None],
    ) -> None:
        assert self._session_handle is not None
        token = f"printy_sel_{secrets.token_hex(6)}"
        options = {
            "handle_token": GLib.Variant("s", token),
            "types": GLib.Variant("u", 1),  # Monitor
            "multiple": GLib.Variant("b", False),
            "cursor_mode": GLib.Variant("u", 2),  # Embedded cursor
            "persist_mode": GLib.Variant("u", 0),  # Do not request unused persistence
        }

        def _on_selected(code: int, _results: dict) -> None:
            if code == 1:
                self._close_portal_session()
                on_cancel()
                return
            if code != 0:
                self._close_portal_session()
                on_error("Falha ao selecionar fonte de vídeo no ScreenCast.")
                return
            self._step_start_cast(
                selection_px, screenshot_size, audio_sources, on_started, on_error, on_cancel
            )

        self._portal_request(
            "SelectSources",
            GLib.Variant("(oa{sv})", (self._session_handle, options)),
            token,
            _on_selected,
            on_error,
        )

    def _step_start_cast(
        self,
        selection_px: Optional[Tuple[float, float, float, float]],
        screenshot_size: Optional[Tuple[float, float]],
        audio_sources: list[str],
        on_started: Callable[[Path], None],
        on_error: Callable[[str], None],
        on_cancel: Callable[[], None],
    ) -> None:
        assert self._session_handle is not None
        token = f"printy_go_{secrets.token_hex(6)}"
        options = {"handle_token": GLib.Variant("s", token)}

        def _on_started_portal(code: int, results: dict) -> None:
            if code == 1:
                self._close_portal_session()
                on_cancel()
                return
            if code != 0:
                self._close_portal_session()
                on_error("Permissão de gravação negada pelo portal.")
                return

            streams = results.get("streams") or []
            if not streams:
                self._close_portal_session()
                on_error("O portal ScreenCast não retornou nenhum stream de vídeo.")
                return

            node_id, props = streams[0]
            size = props.get("size")
            pos = props.get("position")
            stream_w = int(size[0]) if size and len(size) >= 2 else 0
            stream_h = int(size[1]) if size and len(size) >= 2 else 0
            stream_pos = (
                (int(pos[0]), int(pos[1])) if pos and len(pos) >= 2 else None
            )

            self._open_pw_and_launch(
                node_id=int(node_id),
                stream_w=stream_w,
                stream_h=stream_h,
                stream_pos=stream_pos,
                selection_px=selection_px,
                screenshot_size=screenshot_size,
                audio_sources=audio_sources,
                on_started=on_started,
                on_error=on_error,
            )

        self._portal_request(
            "Start",
            GLib.Variant("(osa{sv})", (self._session_handle, "", options)),
            token,
            _on_started_portal,
            on_error,
        )

    def _open_pw_and_launch(
        self,
        node_id: int,
        stream_w: int,
        stream_h: int,
        stream_pos: Optional[Tuple[int, int]],
        selection_px: Optional[Tuple[float, float, float, float]],
        screenshot_size: Optional[Tuple[float, float]],
        audio_sources: list[str],
        on_started: Callable[[Path], None],
        on_error: Callable[[str], None],
    ) -> None:
        assert self._bus is not None and self._session_handle is not None
        try:
            res, fd_list = self._bus.call_with_unix_fd_list_sync(
                "org.freedesktop.portal.Desktop",
                "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal.ScreenCast",
                "OpenPipeWireRemote",
                GLib.Variant("(oa{sv})", (self._session_handle, {})),
                GLib.VariantType("(h)"),
                Gio.DBusCallFlags.NONE,
                10000,
                None,
                None,
            )
            fd_index = res.unpack()[0]
            self._pw_fd = fd_list.steal_fds()[fd_index]
        except Exception as exc:  # noqa: BLE001
            self._close_portal_session()
            on_error(f"Falha ao abrir PipeWire remote: {exc}")
            return

        out_dir = get_default_videos_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / default_recording_filename()
        self._output_path = out_path

        crop, crop_warning = compute_crop_for_stream(
            stream_w=stream_w,
            stream_h=stream_h,
            selection_px=selection_px,
            screenshot_size=screenshot_size,
            stream_pos=stream_pos,
            active_monitor_geom=getattr(self, "_active_monitor_geom", None),
        )
        if crop_warning:
            self._audio_warning = (
                f"{self._audio_warning} {crop_warning}"
                if self._audio_warning
                else crop_warning
            )

        try:
            desc = build_pipeline_description(
                pw_fd=self._pw_fd,
                node_id=node_id,
                output_path=out_path,
                crop=crop,
                audio_sources=audio_sources,
            )
            pipeline = Gst.parse_launch(desc)
        except Exception as exc:  # noqa: BLE001
            self._cleanup_resources()
            on_error(f"Erro ao montar pipeline GStreamer: {exc}")
            return

        self._pipeline = pipeline
        self._stopping = False

        gst_bus = pipeline.get_bus()
        gst_bus.add_signal_watch()
        self._bus_watch_id = gst_bus.connect("message", self._on_gst_message)

        ret = pipeline.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            self._cleanup_resources()
            on_error("Falha ao iniciar a gravação GStreamer.")
            return

        on_started(out_path)

    def stop_async(
        self, on_finished: Callable[[Optional[Path], Optional[str]], None]
    ) -> None:
        """Send EOS to finalize the MP4 container cleanly, then invoke on_finished(path, err)."""
        if self._pipeline is None or self._stopping:
            on_finished(self._output_path, None)
            return

        self._stopping = True
        self._on_finished_cb = on_finished

        target_pipeline = self._pipeline
        # Send EOS so mp4mux writes the moov atom cleanly
        target_pipeline.send_event(Gst.Event.new_eos())

        # Generous 30s safety timeout for mp4mux faststart on long recordings,
        # strictly scoped to this pipeline instance and cancelled on normal EOS.
        def _force_finish() -> bool:
            self._stop_timeout_id = None
            if self._pipeline is target_pipeline:
                self._finalize_and_notify(
                    "Tempo esgotado ao finalizar o arquivo MP4."
                )
            return GLib.SOURCE_REMOVE

        self._stop_timeout_id = GLib.timeout_add_seconds(30, _force_finish)

    def _on_gst_message(self, _bus: Gst.Bus, msg: Gst.Message) -> None:
        mtype = msg.type
        if mtype == Gst.MessageType.EOS:
            self._finalize_and_notify(None)
        elif mtype == Gst.MessageType.ERROR:
            err, _debug = msg.parse_error()
            self._finalize_and_notify(f"Erro na gravação: {err.message}")

    def _finalize_and_notify(self, error: Optional[str]) -> None:
        out_path = self._output_path
        cb = self._on_finished_cb
        self._on_finished_cb = None
        self._cleanup_resources()

        final_error = error
        kept_path: Optional[Path] = out_path
        if error and out_path is not None and out_path.exists():
            try:
                size = out_path.stat().st_size
            except OSError:
                size = 0
            # Only delete empty/tiny stub files (< 64 KB); keep real recordings!
            if size < 65536:
                try:
                    out_path.unlink()
                except OSError:
                    pass
                kept_path = None
            else:
                final_error = (
                    f"{error} Arquivo parcial mantido em {out_path} "
                    f"(pode estar incompleto)."
                )

        if cb is not None:
            cb(kept_path if not final_error else kept_path, final_error)

    def _close_portal_session(self) -> None:
        if self._bus is not None and self._session_handle is not None:
            try:
                self._bus.call_sync(
                    "org.freedesktop.portal.Desktop",
                    self._session_handle,
                    "org.freedesktop.portal.Session",
                    "Close",
                    None,
                    None,
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                )
            except GLib.Error:
                pass
            self._session_handle = None

    def _cleanup_resources(self) -> None:
        if self._stop_timeout_id is not None:
            GLib.source_remove(self._stop_timeout_id)
            self._stop_timeout_id = None

        if self._pipeline is not None:
            gst_bus = self._pipeline.get_bus()
            if gst_bus is not None:
                if self._bus_watch_id is not None:
                    gst_bus.disconnect(self._bus_watch_id)
                    self._bus_watch_id = None
                gst_bus.remove_signal_watch()
            self._pipeline.set_state(Gst.State.NULL)
            self._pipeline = None

        if self._pw_fd is not None:
            try:
                os.close(self._pw_fd)
            except OSError:
                pass
            self._pw_fd = None

        self._close_portal_session()
        self._stopping = False
