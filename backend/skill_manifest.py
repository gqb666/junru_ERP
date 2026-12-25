"""Validation for the executable skill manifest.

Older manifests omitted optional governance fields; they remain valid and keep
the legacy behavior. New manifests declare runtime expectations explicitly so
credentials, network use, channels and executable entrypoints are reviewable
before a skill enters the model directory.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath


CHANNELS = {"chat", "agent1688", "all"}
NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")
TOOL = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
ENTRY = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.(?:py|js|mjs)")


def _string_list(value, field, pattern):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError(f"{field} 必须为字符串数组")
    out = []
    for item in value:
        if not isinstance(item, str) or not pattern.fullmatch(item):
            raise ValueError(f"{field} 包含无效条目: {item!r}")
        out.append(item)
    if len(set(out)) != len(out):
        raise ValueError(f"{field} 不能重复")
    return out


def validate(manifest):
    """Validate optional governance fields and return normalized entries."""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("skills", []), list):
        raise ValueError("技能清单格式不正确")
    ids = set()
    result = []
    for raw in manifest.get("skills", []):
        if not isinstance(raw, dict):
            raise ValueError("技能清单条目必须是对象")
        sid = raw.get("id")
        if not isinstance(sid, str) or not NAME.fullmatch(sid) or sid in ids:
            raise ValueError(f"技能 id 无效或重复: {sid!r}")
        ids.add(sid)
        repo = raw.get("repo", sid)
        if not isinstance(repo, str) or not NAME.fullmatch(repo):
            raise ValueError(f"仓库名无效: {repo!r}")
        credentials = _string_list(raw.get("credentials", []), "credentials", TOOL)
        entrypoints = _string_list(raw.get("entrypoints", []), "entrypoints", ENTRY)
        for entry in entrypoints:
            path = PurePosixPath(entry)
            if path.is_absolute() or ".." in path.parts or "\\" in entry or ":" in entry:
                raise ValueError(f"入口路径无效: {entry!r}")
        channel = raw.get("channel", "all")
        if channel not in CHANNELS:
            raise ValueError(f"channel 无效: {channel!r}")
        for field in ("side_effect", "network"):
            if field in raw and type(raw[field]) is not bool:
                raise ValueError(f"{field} 必须为布尔值")
        required_tools = _string_list(raw.get("required_tools", []), "required_tools", TOOL)
        item = dict(raw, repo=repo, channel=channel, credentials=credentials,
                    entrypoints=entrypoints, required_tools=required_tools,
                    side_effect=bool(raw.get("side_effect", False)),
                    network=bool(raw.get("network", False)))
        result.append(item)
    return result
