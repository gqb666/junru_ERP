"""On-disk skill definitions. Directory paths and credentials never enter prompts."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Iterable

import yaml

from .core import need

EXTENSIONS = {".py", ".mjs", ".js"}
REFERENCES = {".md", ".txt", ".json", ".yaml", ".yml", ".csv"}


@lru_cache(maxsize=512)
def metadata(path, timestamp, size):
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    front, body = {}, text
    if text.startswith("---\n"):
        head, sep, body = text[4:].partition("\n---")
        if sep:
            try:
                loaded = yaml.safe_load(head)
                if isinstance(loaded, dict):
                    front = loaded
            except yaml.YAMLError:
                # Keep readable text even when a third-party front matter uses
                # a dialect that isn't YAML. Never infer permissions from it.
                front = {}
    name = str(front.get("displayName") or front.get("name") or path.parent.name)
    first = next((line.strip("# ") for line in body.splitlines() if line.strip()), name)
    description = " ".join(str(front.get("description") or first).split())
    return name[:80], description[:240], front


def registered_files(base, *, references=False):
    """Only registered, contained files. Do not follow symlinks outside the bundle."""
    root = base.resolve()
    folder = root / "references" if references else root
    suffixes = REFERENCES if references else EXTENSIONS
    rows = []
    if not folder.is_dir() or folder.is_symlink():
        return rows
    for path in folder.rglob("*"):
        if path.suffix.lower() not in suffixes or not path.is_file() or path.is_symlink():
            continue
        if not path.resolve().is_relative_to(root):
            continue
        rel = path.relative_to(root)
        if any(p.startswith(".") or p in ("node_modules","__pycache__") for p in rel.parts):
            continue
        if not references and rel.parts[0] in ("references", "workflow", "tests"):
            continue
        if len(rel.as_posix()) <= 300:
            rows.append(rel.as_posix())
    return sorted(rows, key=lambda key:(key.count("/"), key))


def resolve_file(item, relative, *, reference=False):
    base = Path(item["path"]).resolve()
    need(relative and not Path(relative).is_absolute() and "\\" not in relative
         and ".." not in Path(relative).parts and ":" not in relative,
         "请使用技能目录内的相对路径。", 403, "SKILL_PATH")
    choices = registered_files(base, references=reference)
    need(relative in choices, "文件不在本技能的可用清单中。", 403, "SKILL_PATH")
    path = (base / relative).resolve()
    need(path.is_relative_to(base) and path.is_file(), "技能文件不可用。", 403, "SKILL_PATH")
    return path


def describe(path, manifest, keys, configured, disabled, official):
    stat = path.stat()
    name, description, meta = metadata(path, stat.st_mtime_ns, stat.st_size)
    sid = path.parent.name
    declared = manifest.get("credentials", meta.get("credentials"))
    if declared is None:
        declared = ["ALI_1688_AK"] if official and "1688" in sid else []
    if isinstance(declared, str):
        declared = [declared]
    required = [key for key in keys if key in declared]
    missing = [key for key in required if key not in configured]
    # An official manifest can impose confirmation even if a document omits it.
    effect = bool(manifest.get("side_effect") or meta.get("side_effect") or meta.get("access") == "write_confirm")
    access = "write_confirm" if effect else "readonly"
    state = "disabled" if sid in disabled else "needs_config" if missing else "ready"
    return dict(id=sid, name=name, description=description, source="official_1688" if official else "local",
                status=state, missing=missing, access=access, path=str(path.parent), credentials=required,
                category=manifest.get("category", "1688经营" if official else "文档与通用"),
                side_effect=effect, installed=True,
                channel=manifest.get("channel", "all"), network=bool(manifest.get("network", False)),
                entrypoints=list(manifest.get("entrypoints", [])),
                required_tools=list(manifest.get("required_tools", [])))


def documents(root, overrides) -> Iterable[tuple[Path, bool]]:
    """Overlay atomically published bundles over the immutable shipped catalog."""
    for group in ("next-1688","local"):
        official = group == "next-1688"
        group_root = (root/group).resolve()
        if not group_root.is_relative_to(root.resolve()):
            continue
        taken = set()
        if official:
            for sid, folder in sorted(overrides.items()):
                doc = folder / "SKILL.md"
                if doc.is_file() and not doc.is_symlink():
                    taken.add(sid)
                    yield doc, True
        for doc in sorted(group_root.rglob("SKILL.md")):
            if (doc.parent.name in taken or doc.is_symlink() or not doc.resolve().is_relative_to(group_root)
                    or any(p.startswith(".") for p in doc.relative_to(group_root).parts)):
                continue
            yield doc, official


def overlays(runtime: Path, manifest):
    try:
        active = json.loads((runtime / "active.json").read_text("utf8"))
    except (OSError, ValueError):
        return {}
    result = {}
    for sid, version in active.items():
        if sid not in manifest or not re.fullmatch("[a-f0-9]{32}", str(version)):
            continue
        folder = (runtime / "releases" / version / sid).resolve()
        if folder.is_relative_to(runtime.resolve()):
            result[sid] = folder
    return result
