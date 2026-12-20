from __future__ import annotations

import getpass
import logging
import os
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


def app_temp_dir() -> Path:
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg_cache:
        base = Path(xdg_cache) / "cutie" / "tmp"
    elif os.name == "posix":
        uid = getattr(os, "getuid", lambda: None)()
        suffix = str(uid) if uid is not None else getpass.getuser()
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
        if xdg_runtime and Path(xdg_runtime).is_dir():
            base = Path(xdg_runtime) / "cutie"
        else:
            home_cache = Path.home() / ".cache"
            if home_cache.is_dir() or Path.home().is_dir():
                base = home_cache / "cutie" / "tmp"
            else:
                base = Path(tempfile.gettempdir()) / f"cutie-{suffix}"
    else:
        user = getpass.getuser() or "user"
        base = Path(tempfile.gettempdir()) / f"cutie-{user}"
    base.mkdir(parents=True, mode=0o700, exist_ok=True)
    return base


def open_folder(path: Path) -> bool:
    folder = path if path.is_dir() else path.parent
    try:
        subprocess.Popen(["xdg-open", str(folder)])
    except OSError:
        logger.exception("Failed to open folder: %s", folder)
        return False
    return True


def default_output_path(input_path: Path, extension: str = "mp4") -> Path:
    suffix = extension.lstrip(".")
    return input_path.with_name(f"{input_path.stem}-export.{suffix}")
