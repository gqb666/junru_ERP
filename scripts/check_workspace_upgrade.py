"""Restore a synthetic previous-version database and shelf into a second temporary home."""
from pathlib import Path
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT=Path(__file__).resolve().parents[1]
MONTH="2027-09"
BODY=dict(action="receipt",key="restore-check-202709",data=dict(
    number="UPGRADE-0922",payer="模拟付款方",posted_on="2027-09-22",amount="5280.40"))
DATA="仅供恢复测试，模拟内容".encode()


def fixture():
    root=Path.cwd()
    sys.path.insert(0,str(root))
    from fastapi.testclient import TestClient
    from backend import auth,db,config
    from backend.app import BUILD,app,UI_ORIGIN
    home=Path(os.environ["JUNRU_HOME"])
    if (db.use_mysql() or db.engine.dialect.name!="sqlite" or config.HOME!=home or
        Path(db.engine.url.database).resolve().parent!=home.resolve() or config.ROOT!=root):
        raise RuntimeError("Expected isolated test application and database")
    seed=not (home/"sample-result.json").exists()
    with TestClient(app,base_url=UI_ORIGIN,headers={"X-Junru":"workspace"}) as c:
        def post(path,d):
            return c.post("/api/"+path,json=d).raise_for_status().json()
        def state():
            return c.get("/api/state",params={"month":MONTH}).raise_for_status().json()
        def check(view):
            return {key:view[key] for key in ("totals","access","permissions","customer_refs","orders","payments","inquiries")}
        post("session/launch",{"ticket":auth.issue_ticket()})
        if seed:
            grants=state()["permissions"]
            post("command",dict(action="permissions",key="test-grant-0922",data=dict(version=grants["version"],
                roles={"sales":grants["roles"]["sales"]|{"daily":"read"}})))
            row=post("command",BODY)
            item=c.post("/api/work/upload",files={"file":("测试.txt",DATA)}).raise_for_status().json()
            record=dict(version=BUILD,expected=check(state()),file=item["file_id"],payment=row["id"])
            (home/"sample-result.json").write_text(json.dumps(record,ensure_ascii=False),encoding="utf-8")
            print("Prepared",BUILD)
        else:
            record=json.loads((home/"sample-result.json").read_text(encoding="utf-8"))
            restored=check(state())
            for key,expected in record["expected"].items():
                if restored[key]!=expected:raise AssertionError("Restored field mismatch: "+key)
            assert restored["permissions"]["roles"]["sales"]["daily"]=="read"
            assert c.get("/api/work/files/"+record["file"]).raise_for_status().content==DATA
            replay=post("command",BODY)
            assert replay["replayed"] and replay["id"]==record["payment"]
            assert check(state())==restored
            print("Restored",record["version"],"->",BUILD,"ledger, grants, file and unchanged receipt verified")


def checksum(home):
    return {p.relative_to(home):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in home.rglob("*") if p.is_file()}


def run(revision):
    if not re.fullmatch("[0-9a-f]{40}",revision):raise ValueError("Use a trusted full local Git revision")
    raw=subprocess.check_output(["git","archive","--format=tar",revision],cwd=ROOT)
    with tempfile.TemporaryDirectory(prefix="junru-restore-") as tmp:
        temp=Path(tmp)
        previous=temp/"source"
        with tarfile.open(fileobj=io.BytesIO(raw),mode="r:") as files:
            files.extractall(previous,filter="data")
        def invoke(root,home):
            env={**os.environ,"JUNRU_HOME":str(home),"JUNRU_SQLITE":"tests","JUNRU_PORT":"17367","JUNRU_TRIAL":"1"}
            subprocess.run([sys.executable,"-I","-B",str(Path(__file__).resolve()),"--fixture"],
                           cwd=root,env=env,check=True,timeout=100)
        old=temp/"old"
        new=temp/"new"
        old.mkdir()
        invoke(previous,old)
        expected=checksum(old)
        shutil.copytree(old,new)
        invoke(ROOT,new)
        assert expected==checksum(old),"The source backup changed"
        print("PASS original sample home unchanged")


if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("--from-revision")
    args.add_argument("--fixture",action="store_true",help=argparse.SUPPRESS)
    options=args.parse_args()
    if options.fixture:
        home=Path(os.environ["JUNRU_HOME"]).resolve()
        if (not home.parent.name.startswith("junru-restore-") or home.name not in ("old","new")
            or home.parent.parent.resolve()!=Path(tempfile.gettempdir()).resolve()):
            raise RuntimeError("Disposable fixture required")
        fixture()
    elif options.from_revision:run(options.from_revision)
    else:args.error("use --from-revision <trusted local commit>")
