"""Session persistence (docs/FEATURES.md §3).

Stores a tiny JSON blob with the last issue that was open and which forms
were open in it, so the launcher can offer a "continue where you left off"
shortcut. IO is best-effort: any failure is logged to stderr and swallowed --
this is a convenience feature, never a reason to crash the app.

Location (an explicit absolute XDG_DATA_HOME is honoured everywhere;
otherwise %APPDATA% on Windows):
    $XDG_DATA_HOME/ernreader/state.json          (or ~/.local/share on
    Linux/macOS when XDG_DATA_HOME is unset)
    %APPDATA%/ernreader/state.json                (Windows default)
"""

from __future__ import annotations

import os
import sys
import json
import time


def _log(msg: str) -> None:
    print(f"[ernreader] {msg}", file=sys.stderr)


def _state_dir() -> str:
    xdg = os.environ.get("XDG_DATA_HOME")
    # An explicit absolute XDG_DATA_HOME wins on every platform (tests and
    # portable installs rely on it); relative values are ignored per spec.
    if xdg and os.path.isabs(xdg):
        return os.path.join(xdg, "ernreader")
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "ernreader")
    base = os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "ernreader")


def _state_path() -> str:
    return os.path.join(_state_dir(), "state.json")


def load_state() -> dict | None:
    """Return the saved state dict, or None if there is none / it's unreadable."""
    path = _state_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        _log(f"could not read session state ({path}): {exc}")
        return None
    if not isinstance(data, dict):
        return None
    # Sanitize value types: the file is hand-editable/corruptible, and the
    # launcher iterates open_forms trusting them to be strings.
    if not isinstance(data.get("last_issue"), str):
        data.pop("last_issue", None)
    saved_forms = data.get("open_forms")
    if saved_forms is not None and not isinstance(saved_forms, list):
        data["open_forms"] = []
    elif isinstance(saved_forms, list):
        data["open_forms"] = [n for n in saved_forms if isinstance(n, str)]
    return data


def save_state(data: dict) -> None:
    """Persist ``data`` (expected keys: last_issue, open_forms, ts). Never
    raises; IO problems are logged to stderr and otherwise ignored."""
    path = _state_path()
    payload = dict(data)
    payload.setdefault("ts", time.time())
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # Unique per process: a fixed ".tmp" name races between instances.
        tmp_path = f"{path}.{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except OSError as exc:
        _log(f"could not save session state ({path}): {exc}")
