"""Generate a standalone UI preview using disposable sample accounts and the real UI."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]


def snapshots(tmp):
    # Configure the fixture root before importing any part of the application.
    os.environ.update(JUNRU_SQLITE="sample",JUNRU_HOME=str(tmp),JUNRU_TRIAL="1",JUNRU_PORT="17369")
    sys.path.insert(0,str(ROOT))
    from backend import config,db,auth
    from backend.app import app,BUILD,UI_ORIGIN
    from backend.models import User,uid
    from backend.admin import check_password
    from fastapi.testclient import TestClient

    if (db.use_mysql() or db.engine.dialect.name!="sqlite" or config.HOME!=tmp or
            Path(db.engine.url.database).resolve().parent!=tmp.resolve()):
        raise RuntimeError("Preview requires temporary, isolated storage.")
    output={}
    with TestClient(app,base_url=UI_ORIGIN,headers={"X-Junru":"workspace"}) as c:
        for actor in ("U0","L01","S01","F01","P01","B01"):
            if actor=="U0":
                c.post("/api/session/launch",json={"ticket":auth.issue_ticket()}).raise_for_status()
            else:
                password=uid()
                with db.Session.begin() as s:
                    user=s.get(User,actor)
                    user.pw_hash=check_password(password)
                    name=user.username
                c.post("/api/session/login",json=dict(username=name,password=password)).raise_for_status()
            samples=output[actor]={}
            for month in ("2027-08","2027-09","2027-10"):
                d=c.get("/api/state",params={"month":month}).raise_for_status().json()
                assert d["storage"]=="sqlite-sample" and d["identity"]["id"]==actor
                assert not d.get("tokens") and not d.get("providers") and not d.get("personal")
                d.update(today="2027-09-30",audit=[],assistant_rights=[],personal=[],skills=[],mcp_catalog=[])
                d["workspace"]["name"]="离线演示"
                d["rights"]=[k for k in d["rights"] if k not in {"admin","agent","draft","view_drafts"}]
                d.pop("assistant_policy",None)
                d.pop("permissions",None)
                samples[month]=d
    return BUILD,output


def main():
    with tempfile.TemporaryDirectory(prefix="junru-preview-") as folder:
        version,views=snapshots(Path(folder))
        dest=ROOT/"docs"/"预览"/version/"君如协同-离线演示.html"
        dest.parent.mkdir(exist_ok=True,parents=True)
        subprocess.run(["node","scripts/workspace_preview.mjs",str(dest)],cwd=ROOT,
            input=json.dumps(views,ensure_ascii=False).encode("utf-8"),check=True)
        print(dest, dest.stat().st_size)


if __name__=="__main__":main()
