"""Shared Python dependencies for one member in one workspace folder.

The project shell installs packages into this signed environment. The skill
runner mounts the same dependency volume read-only and adds the libraries to
PYTHONPATH, so a package installed once is available to both tools without
sharing an environment between members.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import config

ROOT = Path(os.environ.get("JUNRU_SHARED_ENV_ROOT", "/srv/environments"))


def environment_key(user_id: str, directory_id: str = "") -> str:
    """Return the signed environment for this member and workspace folder."""
    return config.sign("shared-python-env", config.serialize([user_id, directory_id or ""]))


def legacy_project_key(user_id: str, project_id: str) -> str:
    """Read old per-project dependencies after upgrading to the shared store."""
    return config.sign("shell-env", config.serialize([user_id, project_id]))


def libraries(user_id: str, directory_id: str = "", project_id: str = "") -> tuple[Path, ...]:
    """Return existing read-only library directories, shared first.

    The old per-project directory is only a read fallback for already paused
    projects. New installs always go to the shared environment.
    """
    keys = [environment_key(user_id, directory_id)]
    if project_id:
        keys.append(legacy_project_key(user_id, project_id))
    result: list[Path] = []
    for key in keys:
        path = ROOT / key / "active" / "libs"
        try:
            if path.is_symlink() or not path.is_dir():
                continue
        except OSError:
            continue
        if path not in result:
            result.append(path)
    return tuple(result)


def for_turn(turn) -> tuple[Path, ...]:
    """Return shared dependency paths for a conversation turn."""
    actor = getattr(turn, "actor", "")
    if not isinstance(actor, str) or not actor:
        return ()
    return libraries(actor, getattr(turn, "directory_id", "") or "",
                     getattr(turn, "project_id", "") or "")
