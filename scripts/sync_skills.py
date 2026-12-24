"""Publish a complete, versioned skill catalog outside the read-only application."""
from __future__ import annotations

import argparse
from io import BytesIO
import json
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4
from zipfile import ZipFile

import httpx


ROOT = Path(__file__).resolve().parents[1]
HUB = ROOT / "skills_hub"
MANIFEST = HUB / "manifest.json"


def read_manifest():
    return json.loads(MANIFEST.read_text(encoding="utf8"))


def download(item, target):
    """Fetch only the repositories named in the shipped manifest."""
    repo = item["repo"]
    with httpx.Client(timeout=45, trust_env=False, follow_redirects=True) as client:
        response = client.get(f"https://api.github.com/repos/next-1688/{repo}/zipball")
        response.raise_for_status()
    with ZipFile(BytesIO(response.content)) as archive:
        if sum(info.file_size for info in archive.infolist()) > 100*1024*1024:
            raise ValueError("技能包大小超过限制")
        for info in archive.infolist():
            parts = info.filename.split("/")[1:]
            if not parts or info.is_dir() or ".git" in parts:
                continue
            destination = target.joinpath(*parts)
            if (not destination.resolve().is_relative_to(target.resolve())
                    or any(part in ("", "..", ".") or ":" in part or "\\" in part for part in parts)):
                raise ValueError("技能包路径不合法")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, destination.open("xb") as output:
                shutil.copyfileobj(source, output)


def sync(selected=(), *, runtime=None, verify=lambda:None, progress=lambda done,total:None):
    if runtime is None:
        from backend.skill_hub import runtime_path
        runtime = runtime_path()
    manifest = read_manifest()["skills"]
    wanted = [item for item in manifest if not selected or item["id"] in selected]
    if not wanted or set(selected) - {i["id"] for i in wanted}:
        raise ValueError("请选择已登记的技能")
    active = runtime / "active.json"
    index = json.loads(active.read_text(encoding="utf8")) if active.is_file() else {}
    release = uuid4().hex
    directory = runtime / "releases"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runtime, prefix="sync-") as stage:
        source = Path(stage) / "catalog"
        for done, item in enumerate(wanted, 1):
            verify()
            target = source / item["id"]
            download(item, target)
            guide = target / "SKILL.md"
            if not guide.is_file() or not guide.read_text("utf8").strip():
                raise ValueError("缺少技能正文")
            # Keep Junru's environment-only credential adapter when upstream
            # still reads a local profiles.json file.
            jst = target / "scripts" / "jst_erp.mjs"
            if item["id"] == "1688-shop-jushuitan-erp":
                body = jst.read_text("utf8")
                if "JST_APP_SECRET" not in body:
                    shipped = (HUB / "next-1688" / item["id"] / "scripts/jst_erp.mjs").read_text("utf8")
                    start = "function loadProfiles() {"
                    stop = "  if (!fs.existsSync(STORE_FILE))"
                    adapter = shipped[shipped.index(start):shipped.index(stop)]
                    if start not in body:
                        raise ValueError("聚水潭连接器需要新版适配")
                    jst.write_text(body.replace(start,adapter,1), encoding="utf8")
            index[item["id"]] = release
            progress(done,len(wanted))
        verify()
        source.replace(directory/release)
        pointer = Path(stage) / "active.json"
        pointer.write_text(json.dumps(index, ensure_ascii=False),encoding="utf8")
        pointer.replace(active)
    return {"synced":len(wanted),"skills":[item["id"] for item in wanted]}


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser()
    parser.add_argument("skills", nargs="*")
    print(json.dumps(sync(parser.parse_args().skills),ensure_ascii=False))
