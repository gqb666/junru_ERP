"""Sync the pinned next-1688 open-source skills without preserving Git metadata."""
from __future__ import annotations
import argparse, json, shutil, subprocess, tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
HUB=ROOT/"skills_hub"
MANIFEST=HUB/"manifest.json"

def read_manifest():
    return json.loads(MANIFEST.read_text(encoding="utf8"))

def sync(selected=()):
    doc=read_manifest(); wanted=doc["skills"]
    if selected:wanted=[x for x in wanted if x["id"] in selected]
    HUB.mkdir(parents=True,exist_ok=True)
    for item in wanted:
        target=HUB/"next-1688"/item["id"]
        with tempfile.TemporaryDirectory(prefix="junru-skill-") as temp:
            checkout=Path(temp)/"repo"
            subprocess.run(["git","clone","--depth","1",f"https://github.com/next-1688/{item['repo']}.git",str(checkout)],
                           check=True,cwd=ROOT,capture_output=True,text=True)
            skill=checkout/"SKILL.md"
            if not skill.is_file():raise RuntimeError(f"{item['id']} 没有 SKILL.md")
            target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists():shutil.rmtree(target)
            shutil.copytree(checkout,target,ignore=shutil.ignore_patterns(".git"))
    return {"synced":len(wanted),"skills":[x["id"] for x in wanted]}

if __name__=="__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("skills",nargs="*")
    print(json.dumps(sync(parser.parse_args().skills),ensure_ascii=False))
