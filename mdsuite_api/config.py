"""Saved settings: which folder holds each app's vault. Lives in the user's config dir."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Callable, Optional

APP_LABELS = {"bible": "MdBible", "calendar": "MdCalendar", "habits": "MdHabits", "money": "MdMoney",
              "prayer": "MdPrayer"}


def config_path() -> Path:
    """``$MDSUITE_CONFIG`` or ``%APPDATA%\\mdsuite\\config.json`` / ``~/.config/mdsuite/config.json``."""
    env = os.environ.get("MDSUITE_CONFIG")
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "mdsuite" / "config.json"


def load(path: Optional[Path] = None) -> Optional[dict]:
    """The saved ``{app: folder}`` map, or None when there is no (readable) config yet."""
    p = path or config_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    paths = data.get("paths", data)  # tolerate a bare {"bible": "..."} file
    return {k: v for k, v in paths.items() if k in APP_LABELS and isinstance(v, str) and v}


def save(paths: dict, path: Optional[Path] = None) -> Path:
    p = path or config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"paths": paths}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


def prompt_paths(current: Optional[dict] = None, ask: Callable[[str], str] = input,
                 out=sys.stdout) -> dict:
    """Ask for each app's folder. Enter keeps the current value (or skips the app); '-' clears it."""
    current = dict(current or {})
    print("Informe a pasta de cada app (Enter para pular / manter o valor atual, '-' para remover).",
          file=out)
    result = {}
    for app, label in APP_LABELS.items():
        cur = current.get(app)
        while True:
            hint = f" [{cur}]" if cur else ""
            answer = ask(f"  {label}{hint}: ").strip().strip('"').strip("'")
            if answer == "-":
                break
            if not answer:
                if cur:
                    result[app] = cur
                break
            folder = Path(answer).expanduser()
            if folder.is_dir():
                result[app] = str(folder.resolve())
                break
            print(f"    pasta não encontrada: {folder}", file=out)
    return result
