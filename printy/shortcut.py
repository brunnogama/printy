"""Configure GNOME keyboard shortcut so pressing Print launches Printy."""

from __future__ import annotations

import ast
import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_KB_SCHEMA = (
    "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
)
CUSTOM_KB_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"
SHELL_KB_SCHEMA = "org.gnome.shell.keybindings"


class ShortcutError(RuntimeError):
    """Raised when reading or updating GNOME gsettings fails safely."""


def _backup_file_path() -> Path:
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_config) if xdg_config else (Path.home() / ".config")
    return base / "printy" / "shortcut_backup.json"


def _gsettings_get(schema: str, key: str) -> str:
    try:
        res = subprocess.run(
            ["gsettings", "get", schema, key],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        raise ShortcutError(
            f"gsettings get {schema} {key} falhou: {detail}"
        ) from exc
    return res.stdout.strip()


def _gsettings_set(schema: str, key: str, value: str) -> None:
    try:
        subprocess.run(
            ["gsettings", "set", schema, key, value],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        raise ShortcutError(
            f"gsettings set {schema} {key} {value} falhou: {detail}"
        ) from exc


def _parse_str_list(raw: str) -> List[str]:
    """Strictly parse a GVariant string array (as), raising ShortcutError on malformed output."""
    cleaned = raw.strip()
    if cleaned.startswith("@as "):
        cleaned = cleaned[4:].strip()
    try:
        parsed = ast.literal_eval(cleaned)
    except (SyntaxError, ValueError) as exc:
        raise ShortcutError(
            f"Saída inesperada do gsettings ao ler lista de atalhos: {raw!r}"
        ) from exc
    if not isinstance(parsed, list) or not all(isinstance(i, str) for i in parsed):
        raise ShortcutError(
            f"Tipo inesperado do gsettings ao ler lista de atalhos: {raw!r}"
        )
    return list(parsed)


def _format_str_list(items: List[str]) -> str:
    if not items:
        return "[]"
    escaped = [item.replace("\\", "\\\\").replace("'", "\\'") for item in items]
    return "[" + ", ".join(f"'{e}'" for e in escaped) + "]"


def _unquote_gvariant_str(raw: str) -> str:
    try:
        val = ast.literal_eval(raw.strip())
        if isinstance(val, str):
            return val
    except (SyntaxError, ValueError):
        pass
    return raw.strip().strip("'\"")


def _save_backup(data: Dict[str, Any]) -> None:
    path = _backup_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _load_backup() -> Optional[Dict[str, Any]]:
    path = _backup_file_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def setup_print_shortcut(command: str = "printy") -> str:
    """Bind the GNOME `Print` key to launch Printy, backing up prior settings first."""
    prev_shell_binding = _gsettings_get(SHELL_KB_SCHEMA, "show-screenshot-ui")
    raw_paths = _gsettings_get(MEDIA_KEYS_SCHEMA, "custom-keybindings")
    paths = _parse_str_list(raw_paths)

    target_path: Optional[str] = None
    replaced_entry: Optional[Dict[str, str]] = None

    for path in paths:
        rel_schema = f"{CUSTOM_KB_SCHEMA}:{path}"
        try:
            binding = _unquote_gvariant_str(_gsettings_get(rel_schema, "binding"))
            name = _unquote_gvariant_str(_gsettings_get(rel_schema, "name"))
            cmd = _unquote_gvariant_str(_gsettings_get(rel_schema, "command"))
        except ShortcutError:
            continue
        if name.lower() == "printy":
            target_path = path
            break
        if binding == "Print" and target_path is None:
            target_path = path
            replaced_entry = {
                "path": path,
                "name": name,
                "command": cmd,
                "binding": binding,
            }

    # Only save backup if we don't already have one (preserve original user config)
    if _load_backup() is None:
        _save_backup(
            {
                "show_screenshot_ui": prev_shell_binding,
                "replaced_custom": replaced_entry,
            }
        )

    _gsettings_set(SHELL_KB_SCHEMA, "show-screenshot-ui", "[]")

    if target_path is None:
        target_path = f"{CUSTOM_KB_BASE}/printy/"
        if target_path not in paths:
            paths.append(target_path)
            _gsettings_set(
                MEDIA_KEYS_SCHEMA, "custom-keybindings", _format_str_list(paths)
            )

    rel_schema = f"{CUSTOM_KB_SCHEMA}:{target_path}"
    escaped_cmd = command.replace("\\", "\\\\").replace("'", "\\'")
    _gsettings_set(rel_schema, "name", "'Printy'")
    _gsettings_set(rel_schema, "command", f"'{escaped_cmd}'")
    _gsettings_set(rel_schema, "binding", "'Print'")

    return (
        f"Atalho 'Print' configurado para executar '{command}' "
        f"({target_path})."
    )


def restore_default_shortcut() -> str:
    """Restore previous Print shortcut from backup (or GNOME default if none)."""
    raw_paths = _gsettings_get(MEDIA_KEYS_SCHEMA, "custom-keybindings")
    paths = _parse_str_list(raw_paths)
    backup = _load_backup()

    replaced = backup.get("replaced_custom") if backup else None
    remaining: List[str] = []

    for path in paths:
        rel_schema = f"{CUSTOM_KB_SCHEMA}:{path}"
        try:
            name = _unquote_gvariant_str(_gsettings_get(rel_schema, "name"))
        except ShortcutError:
            remaining.append(path)
            continue

        if name.lower() == "printy":
            if replaced and replaced.get("path") == path:
                # Restore the exact previous custom keybinding (e.g. Flameshot)
                for field in ("name", "command", "binding"):
                    val = str(replaced[field]).replace("\\", "\\\\").replace("'", "\\'")
                    _gsettings_set(rel_schema, field, f"'{val}'")
                remaining.append(path)
            continue
        remaining.append(path)

    _gsettings_set(
        MEDIA_KEYS_SCHEMA, "custom-keybindings", _format_str_list(remaining)
    )

    prev_shell = (
        str(backup["show_screenshot_ui"])
        if backup and backup.get("show_screenshot_ui")
        else "['Print']"
    )
    _gsettings_set(SHELL_KB_SCHEMA, "show-screenshot-ui", prev_shell)

    # Remove backup once restored
    bpath = _backup_file_path()
    try:
        if bpath.exists():
            bpath.unlink()
    except OSError:
        pass

    return "Atalho anterior da tecla 'Print' restaurado com sucesso."
