"""Shared Python dependencies for the whole workspace.

The project shell and skill runner use one workspace-wide dependency volume.
Execution permission remains per employee, while installed packages are shared
so one employee can prepare an environment for the team.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import config

ROOT = Path(os.environ.get("JUNRU_SHARED_ENV_ROOT", "/srv/environments"))


def environment_key(user_id: str = "", directory_id: str = "") -> str:
    """Return the one shared dependency environment for this workspace.

    Legacy arguments are accepted so old callers and paused jobs continue to
    resolve, but they intentionally do not participate in the key.
    """
    return config.sign("shared-python-env", "workspace:main")


def legacy_project_key(user_id: str, project_id: str) -> str:
    """Read old per-project dependencies after upgrading to the shared store."""
    return config.sign("shell-env", config.serialize([user_id, project_id]))


def libraries(user_id: str, directory_id: str = "", project_id: str = "") -> tuple[Path, ...]:
    """Return existing read-only library directories, shared first.

    The old per-project directory is only a read fallback for already paused
    projects. New installs always go to the shared environment.
    """
    keys = [environment_key()]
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
