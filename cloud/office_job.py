"""Render one structured Office job with a fixed Node entry point, without shell evaluation."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess


def render(body, cwd, *, local=False):
    if body.get("kind") not in {"docx", "pptx"}:
        raise ValueError("invalid office document")
    node = shutil.which("node") if local else "/opt/node/node"
    script = Path(__file__).resolve().parents[1]/"office"/"render.cjs" if local else Path("/opt/office.cjs")
    env = dict(HOME=str(cwd), TEMP=str(cwd), TMPDIR=str(cwd), LANG="C.UTF-8",
               LD_LIBRARY_PATH="/opt/node", UV_THREADPOOL_SIZE="2")
    if local:
        env.update({k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "NODE_PATH") if k in os.environ})
    if not node:
        raise ValueError("missing node")
    payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf8")
    if len(payload)>512*1024:
        raise ValueError("oversized job")
    p = subprocess.run([node, "--max-old-space-size=180", "--v8-pool-size=2", str(script)],
                       input=payload, env=env, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=24)
    if p.returncode or not p.stdout.startswith(b"PK") or len(p.stdout)>5*1024**2:
        raise ValueError("office render failed")
    return p.stdout


def generate(job, cwd):
    return {"body": base64.b64encode(render(job["document"], cwd)).decode("ascii")}
