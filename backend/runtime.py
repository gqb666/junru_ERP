"""Optional Windows scheduling preference for this app instance, never a system policy."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import sys


def local_cpu_mask(home: Path | None = None) -> int:
    """Zero or no profile preserves the host's normal scheduling."""
    value = os.getenv("JUNRU_CPU_MASK")
    if value is None:
        if home is None:
            home = Path(os.getenv("JUNRU_HOME") or Path(os.getenv("LOCALAPPDATA", Path.home())) / "Junru" / "Workspace")
        path = home / "junru-cpu-mask.txt"
        if not path.is_file():
            return 0
        with path.open("r", encoding="ascii") as settings:
            value = settings.read(40)
    value = value.strip()
    if not value or len(value) > 18:
        return 0
    mask = int(value, 0)
    return mask if 0 < mask < 1 << 64 else 0


def apply_local_profile(home: Path | None = None) -> int:
    """Only narrow our own process to allowed CPUs. Ignore unavailable or stale profiles."""
    if sys.platform != "win32":
        return 0
    try:
        mask = local_cpu_mask(home)
        if not mask:
            return 0
        import win32api
        import win32process
        import pywintypes
        try:
            process = win32api.GetCurrentProcess()
            allowed, _ = win32process.GetProcessAffinityMask(process)
            requested = mask & allowed
            if requested and requested != allowed:
                win32process.SetProcessAffinityMask(process, requested)
            return requested
        except pywintypes.error:
            logging.getLogger("junru").warning("无法应用本机运行配置，保留默认调度。")
            return 0
    except (ImportError, ValueError, OSError, OverflowError):
        logging.getLogger("junru").warning("本机运行配置不可用，保留默认调度。")
        return 0