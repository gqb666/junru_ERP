"""Deterministic execution keys for isolated member workspaces.

Dependencies are shared by one member and personal folder so installs remain
reusable within that work area.  Source checkouts additionally include the
conversation and project, which keeps two parallel sessions from overwriting
one another while preserving the same checkout during follow-up turns.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import config

ROOT = Path(os.environ.get("JUNRU_SHARED_ENV_ROOT", "/srv/environments"))


def environment_key(user_id: str = "", directory_id: str = "") -> str:
    """Return the dependency environment for one member/folder workspace."""
    # Keep the no-argument compatibility key for paused jobs and diagnostics.
    # Live turns always pass the authenticated member and folder below.
    if not user_id and not directory_id:
        return config.sign("shared-python-env", "workspace:main")
    return config.sign("shared-python-env", config.serialize([user_id or "anonymous", directory_id or "root"]))


def workspace_key(user_id: str = "", directory_id: str = "", project_id: str = "", thread_id: str = "") -> str:
    """Return a per-conversation checkout key.

    The value is an HMAC and is safe to pass through the isolated worker as an
    opaque directory name.  It intentionally includes the thread so two chats
    can edit a same-named file concurrently without crossing streams.
    """
    return config.sign("project-workspace", config.serialize([
        user_id or "anonymous", directory_id or "root", project_id or "adhoc", thread_id or "session"
    ]))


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
