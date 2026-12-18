"""Automated tests for Printy's annotations, canvas, shortcut manager, and CLI."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cairo

from printy import shortcut
from printy.annotations import (
    PALETTE,
    Annotation,
    AnnotationStack,
    ToolType,
    render_annotation,
)
from printy.capture import _is_safe_portal_temp_path
from printy.clipboard import save_surface_to_file, surface_to_png_bytes
from printy.main import build_arg_parser


class TestAnnotations(unittest.TestCase):
    def _make_base_surface(self, w: int = 320, h: int = 240) -> cairo.ImageSurface:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        ctx = cairo.Context(surf)
        ctx.set_source_rgb(0.2, 0.4, 0.7)
        ctx.paint()
        surf.flush()
        return surf

    def test_all_tools_render_without_error(self) -> None:
        base = self._make_base_surface()
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, 320, 240)
        ctx = cairo.Context(out)
        ctx.set_source_surface(base, 0, 0)
        ctx.paint()

        color = PALETTE[0][1]
        annotations = [
            Annotation(ToolType.PENCIL, color, 4.0, points=[(10, 10), (30, 25), (60, 40)]),
            Annotation(ToolType.HIGHLIGHTER, PALETTE[2][1], 6.0, points=[(20, 60), (140, 60)]),
            Annotation(ToolType.LINE, color, 3.0, points=[(10, 100), (100, 120)]),
            Annotation(ToolType.ARROW, color, 4.0, points=[(40, 180), (180, 90)]),
            Annotation(ToolType.RECTANGLE, PALETTE[3][1], 3.0, filled=True, points=[(150, 20), (260, 90)]),
            Annotation(ToolType.ELLIPSE, PALETTE[4][1], 3.0, filled=False, points=[(160, 110), (280, 200)]),
            Annotation(ToolType.TEXT, (1, 1, 1, 1), 4.0, points=[(20, 200)], text="Printy!", font_size=22),
            Annotation(ToolType.REDACT, color, 4.0, points=[(200, 140), (300, 220)]),
            Annotation(ToolType.NUMBER, color, 4.0, points=[(290, 40)], number=1),
        ]

        for ann in annotations:
            self.assertTrue(ann.is_valid(), f"{ann.tool} should be valid")
            render_annotation(ctx, ann, base_surface=base)

        out.flush()
        png = surface_to_png_bytes(out)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png), 500)

    def test_degenerate_shapes_are_rejected(self) -> None:
        color = PALETTE[0][1]
        for tool in (ToolType.RECTANGLE, ToolType.ELLIPSE, ToolType.REDACT):
            # Zero height, large width -> must be rejected
            flat = Annotation(tool, color, points=[(10, 50), (100, 50)])
            self.assertFalse(flat.is_valid(), f"{tool} with 0 height must be invalid")
            # Zero width, large height -> must be rejected
            thin = Annotation(tool, color, points=[(50, 10), (50, 100)])
            self.assertFalse(thin.is_valid(), f"{tool} with 0 width must be invalid")

    def test_stack_undo_redo_and_undoable_clear(self) -> None:
        stack = AnnotationStack()
        self.assertFalse(stack.can_undo)
        self.assertEqual(stack.next_number(), 1)

        a1 = Annotation(ToolType.NUMBER, PALETTE[0][1], points=[(10, 10)], number=1)
        a2 = Annotation(ToolType.NUMBER, PALETTE[0][1], points=[(40, 40)], number=2)
        stack.push(a1)
        stack.push(a2)
        self.assertEqual(stack.next_number(), 3)

        self.assertTrue(stack.undo())
        self.assertEqual(stack.next_number(), 2)
        self.assertTrue(stack.can_redo)

        self.assertTrue(stack.redo())
        self.assertEqual(stack.next_number(), 3)

        # Clear must be undoable
        stack.clear()
        self.assertEqual(len(stack.items), 0)
        self.assertTrue(stack.can_undo)
        self.assertTrue(stack.undo())
        self.assertEqual(len(stack.items), 2)
        self.assertEqual(stack.next_number(), 3)

    def test_save_png_file(self) -> None:
        surf = self._make_base_surface(120, 80)
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "test_out.png"
            saved = save_surface_to_file(surf, target)
            self.assertTrue(saved.exists())
            self.assertGreater(saved.stat().st_size, 100)

    def test_cli_parser(self) -> None:
        parser = build_arg_parser()
        args = parser.parse_args(["--delay", "500", "--setup-shortcut"])
        self.assertEqual(args.delay, 500)
        self.assertTrue(args.setup_shortcut)

    def test_safe_portal_temp_path_check(self) -> None:
        with tempfile.NamedTemporaryFile(prefix="printy_test_") as tf:
            self.assertTrue(_is_safe_portal_temp_path(tf.name))
        self.assertFalse(_is_safe_portal_temp_path("/etc/passwd"))

    def test_crop_surface_to_active_monitor_multimonitor(self) -> None:
        from printy.capture import crop_surface_to_monitor

        # Two side-by-side 1920x1080 monitors -> stitched 3840x1080 screenshot
        stitched = cairo.ImageSurface(cairo.FORMAT_ARGB32, 3840, 1080)
        geoms = [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]

        # Active monitor is the right monitor (where the mouse is)
        cropped, offset = crop_surface_to_monitor(stitched, geoms, (1920, 0, 1920, 1080))
        self.assertEqual(cropped.get_width(), 1920)
        self.assertEqual(cropped.get_height(), 1080)
        self.assertEqual(offset, (1920, 0))

        # Single monitor returns surface unchanged
        single, offset_single = crop_surface_to_monitor(
            cropped, [(0, 0, 1920, 1080)], (0, 0, 1920, 1080)
        )
        self.assertIs(single, cropped)
        self.assertEqual(offset_single, (0, 0))


class TestShortcutManager(unittest.TestCase):
    def test_parse_str_list_rejects_malformed_output(self) -> None:
        self.assertEqual(shortcut._parse_str_list("@as []"), [])
        self.assertEqual(shortcut._parse_str_list("['/a/', '/b/']"), ["/a/", "/b/"])
        with self.assertRaises(shortcut.ShortcutError):
            shortcut._parse_str_list("not valid gvariant")
        with self.assertRaises(shortcut.ShortcutError):
            shortcut._parse_str_list("123")

    def test_setup_and_restore_preserves_previous_print_binding(self) -> None:
        store = {
            (shortcut.SHELL_KB_SCHEMA, "show-screenshot-ui"): "@as []",
            (shortcut.MEDIA_KEYS_SCHEMA, "custom-keybindings"): (
                "['/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/', "
                "'/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/']"
            ),
            (
                f"{shortcut.CUSTOM_KB_SCHEMA}:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/",
                "name",
            ): "'ulauncher'",
            (
                f"{shortcut.CUSTOM_KB_SCHEMA}:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/",
                "command",
            ): "'ulauncher-toggle'",
            (
                f"{shortcut.CUSTOM_KB_SCHEMA}:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/",
                "binding",
            ): "'<Control>space'",
            (
                f"{shortcut.CUSTOM_KB_SCHEMA}:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/",
                "name",
            ): "'Flameshot'",
            (
                f"{shortcut.CUSTOM_KB_SCHEMA}:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/",
                "command",
            ): "'flameshot gui'",
            (
                f"{shortcut.CUSTOM_KB_SCHEMA}:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/",
                "binding",
            ): "'Print'",
        }

        def fake_get(schema: str, key: str) -> str:
            return store[(schema, key)]

        def fake_set(schema: str, key: str, value: str) -> None:
            store[(schema, key)] = value

        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": td}),
                mock.patch.object(shortcut, "_gsettings_get", side_effect=fake_get),
                mock.patch.object(shortcut, "_gsettings_set", side_effect=fake_set),
            ):
                shortcut.setup_print_shortcut("printy")
                c1 = f"{shortcut.CUSTOM_KB_SCHEMA}:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/"
                self.assertEqual(store[(c1, "name")], "'Printy'")
                self.assertEqual(store[(c1, "command")], "'printy'")
                self.assertEqual(store[(c1, "binding")], "'Print'")

                # Restore must bring Flameshot back intact without touching custom0
                shortcut.restore_default_shortcut()
                self.assertEqual(store[(c1, "name")], "'Flameshot'")
                self.assertEqual(store[(c1, "command")], "'flameshot gui'")
                self.assertEqual(store[(c1, "binding")], "'Print'")
                self.assertEqual(
                    store[(shortcut.SHELL_KB_SCHEMA, "show-screenshot-ui")], "@as []"
                )


class TestCanvasAndClipboard(unittest.TestCase):
    def test_canvas_uniform_viewport_and_crop_export(self) -> None:
        from printy.canvas import ScreenshotCanvas

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 3840, 1080)
        canvas = ScreenshotCanvas(surf)

        # Multi-monitor aspect ratio must scale uniformly without stretching
        scale, off_x, off_y = canvas._viewport(1920, 1080)
        self.assertAlmostEqual(scale, 0.5)
        self.assertAlmostEqual(off_x, 0.0)
        self.assertAlmostEqual(off_y, 270.0)

        # Explicit selection crop at native resolution
        canvas.selection = (100.0, 50.0, 400.0, 200.0)
        canvas.fullscreen_mode = False
        exported = canvas.render_export_surface()
        self.assertEqual(exported.get_width(), 400)
        self.assertEqual(exported.get_height(), 200)

        # Keyboard nudge updates selection bounds safely
        canvas.nudge_selection(10.0, 5.0)
        self.assertIsNotNone(canvas.selection)
        assert canvas.selection is not None
        self.assertGreater(canvas.selection[0], 100.0)
        self.assertGreater(canvas.selection[1], 50.0)

    def test_wl_copy_timeout_kills_process_and_returns_false(self) -> None:
        import subprocess
        from printy import clipboard

        fake_proc = mock.MagicMock()
        fake_proc.stdin = mock.MagicMock()
        fake_proc.wait.side_effect = [
            subprocess.TimeoutExpired(cmd="wl-copy", timeout=1.5),
            0,
        ]

        with (
            mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}),
            mock.patch.object(clipboard.shutil, "which", return_value="/usr/bin/wl-copy"),
            mock.patch.object(clipboard.subprocess, "Popen", return_value=fake_proc),
        ):
            self.assertFalse(clipboard._try_wl_copy(b"\x89PNG"))
            fake_proc.kill.assert_called_once()


class TestRecorder(unittest.TestCase):
    def test_compute_crop_single_and_multimonitor(self) -> None:
        from printy.recorder import compute_crop_for_stream

        # Single monitor: even-aligned H.264 crop
        crop, warn = compute_crop_for_stream(
            1920, 1080, (193.0, 219.0, 961.0, 437.0), (1920.0, 1080.0)
        )
        self.assertIsNone(warn)
        out_w = 1920 - crop.left - crop.right
        out_h = 1080 - crop.top - crop.bottom
        self.assertEqual(crop.left % 2, 0)
        self.assertEqual(crop.top % 2, 0)
        self.assertEqual(out_w % 2, 0)
        self.assertEqual(out_h % 2, 0)

        # Multi-monitor: selection on second monitor (x=1920..3840)
        crop2, warn2 = compute_crop_for_stream(
            1920,
            1080,
            selection_px=(2020.0, 100.0, 400.0, 300.0),
            screenshot_size=(3840.0, 1080.0),
            stream_pos=(1920, 0),
        )
        self.assertIsNone(warn2)
        self.assertEqual(crop2.left, 100)
        self.assertEqual(crop2.top, 100)
        self.assertEqual(1920 - crop2.left - crop2.right, 400)
        self.assertEqual(1080 - crop2.top - crop2.bottom, 300)

        # Multi-monitor mismatch: identical 1920x1080 monitors, user drew selection on
        # right monitor (1920, 0) but picked left monitor (0, 0) in portal -> must NOT crop wrong monitor!
        crop4, warn4 = compute_crop_for_stream(
            1920,
            1080,
            selection_px=(100.0, 100.0, 400.0, 300.0),
            screenshot_size=(1920.0, 1080.0),
            stream_pos=(0, 0),
            active_monitor_geom=(1920, 0, 1920, 1080),
        )
        self.assertTrue(crop4.is_empty())
        self.assertIsNotNone(warn4)

        # Same monitor confirmed via active_monitor_geom == stream_pos -> crops cleanly
        crop5, warn5 = compute_crop_for_stream(
            1920,
            1080,
            selection_px=(100.0, 100.0, 400.0, 300.0),
            screenshot_size=(1920.0, 1080.0),
            stream_pos=(1920, 0),
            active_monitor_geom=(1920, 0, 1920, 1080),
        )
        self.assertIsNone(warn5)
        self.assertEqual(crop5.left, 100)
        self.assertEqual(1920 - crop5.left - crop5.right, 400)

    def test_build_pipeline_with_system_and_mic_audio(self) -> None:
        from printy.recorder import CropRegion, build_pipeline_description

        desc = build_pipeline_description(
            pw_fd=7,
            node_id=42,
            output_path=Path("/tmp/test_rec.mp4"),
            crop=CropRegion(left=10, right=20, top=12, bottom=14),
            audio_sources=["sink.monitor", "mic.source"],
        )
        self.assertIn("mp4mux name=mux fragment-duration=1000", desc)
        self.assertIn("pipewiresrc fd=7 path=42", desc)
        self.assertIn("videocrop left=10 right=20 top=12 bottom=14", desc)
        self.assertIn("audiomixer name=amix", desc)
        self.assertIn('device="sink.monitor"', desc)
        self.assertIn('device="mic.source"', desc)

    def test_build_pipeline_with_single_audio_source(self) -> None:
        from printy.recorder import build_pipeline_description

        desc = build_pipeline_description(
            pw_fd=5,
            node_id=99,
            output_path=Path("/tmp/test_rec2.mp4"),
            crop=None,
            audio_sources=["sink.monitor"],
        )
        self.assertNotIn("audiomixer", desc)
        self.assertIn('device="sink.monitor"', desc)
        self.assertNotIn("videocrop", desc)

    def test_finalize_error_keeps_large_mp4_and_removes_tiny_stub(self) -> None:
        from printy.recorder import ScreenRecorder

        # 1. Tiny stub (< 64 KB) is removed cleanly
        rec1 = ScreenRecorder()
        with tempfile.TemporaryDirectory() as td:
            tiny = Path(td) / "tiny.mp4"
            tiny.write_bytes(b"stub")
            rec1._output_path = tiny
            rec1._stop_timeout_id = 12345
            res1: list[tuple[object, object]] = []
            rec1._on_finished_cb = lambda p, e: res1.append((p, e))

            with mock.patch("printy.recorder.GLib.source_remove") as mock_rm:
                rec1._finalize_and_notify("Erro simulado")
                mock_rm.assert_called_once_with(12345)

            self.assertFalse(tiny.exists())
            self.assertEqual(res1, [(None, "Erro simulado")])

        # 2. Real recording (>= 64 KB) is preserved and path is reported
        rec2 = ScreenRecorder()
        with tempfile.TemporaryDirectory() as td:
            big = Path(td) / "real.mp4"
            big.write_bytes(b"0" * 100_000)
            rec2._output_path = big
            res2: list[tuple[object, object]] = []
            rec2._on_finished_cb = lambda p, e: res2.append((p, e))

            rec2._finalize_and_notify("Timeout")
            self.assertTrue(big.exists())
            self.assertEqual(res2[0][0], big)
            self.assertIn("Arquivo parcial mantido", str(res2[0][1]))


def _has_display() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gtk

        return Gtk.init_check() and Gdk.Display.get_default() is not None
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_has_display(), "requires a graphical session")
class TestFlameshotCanvas(unittest.TestCase):
    """Flameshot-style flow: no selection first, drag to select, tools inside it."""

    def _canvas(self):
        from printy.canvas import ScreenshotCanvas

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 600)
        events: list[str] = []
        canvas = ScreenshotCanvas(surf, on_selection_changed=lambda: events.append("sel"))
        canvas.get_width = lambda: 800  # type: ignore[method-assign]
        canvas.get_height = lambda: 600  # type: ignore[method-assign]
        return canvas, events

    def test_starts_without_selection(self) -> None:
        canvas, _ = self._canvas()
        self.assertIsNone(canvas.selection)
        self.assertFalse(canvas.has_selection())

    def test_drag_creates_selection_and_reports_adjusting(self) -> None:
        canvas, events = self._canvas()
        canvas._on_drag_begin(None, 100, 100)
        canvas._on_drag_update(None, 200, 150)
        self.assertTrue(canvas.is_adjusting_selection())
        canvas._on_drag_end(None, 200, 150)
        self.assertFalse(canvas.is_adjusting_selection())
        self.assertEqual(canvas.selection, (100.0, 100.0, 200.0, 150.0))
        self.assertTrue(events)

    def test_tiny_drag_is_discarded(self) -> None:
        canvas, _ = self._canvas()
        canvas._on_drag_begin(None, 100, 100)
        canvas._on_drag_update(None, 2, 2)
        canvas._on_drag_end(None, 2, 2)
        self.assertIsNone(canvas.selection)

    def test_drawing_outside_selection_is_ignored(self) -> None:
        canvas, _ = self._canvas()
        canvas.selection = (100.0, 100.0, 200.0, 150.0)
        canvas.set_tool(ToolType.RECTANGLE)
        canvas._on_drag_begin(None, 500, 400)  # outside
        canvas._on_drag_update(None, 50, 50)
        canvas._on_drag_end(None, 50, 50)
        self.assertEqual(canvas.stack.items, [])
        canvas._on_drag_begin(None, 120, 120)  # inside
        canvas._on_drag_update(None, 60, 60)
        canvas._on_drag_end(None, 60, 60)
        self.assertEqual(len(canvas.stack.items), 1)

    def test_select_all_and_reset(self) -> None:
        canvas, _ = self._canvas()
        canvas.select_all()
        self.assertEqual(canvas.selection, (0.0, 0.0, 800.0, 600.0))
        canvas.reset_selection_and_annotations()
        self.assertIsNone(canvas.selection)
        self.assertEqual(canvas.tool, ToolType.SELECT)


if __name__ == "__main__":
    unittest.main()
