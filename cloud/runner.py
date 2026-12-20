"""Junru Linux worker. Transport accepts one JSON request, never a shell command."""
from pathlib import Path
import datetime
import json
import os
import re
import secrets
import select
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parent
SKILL=ROOT/"shop-77b2adddaa33c3c8b77f48962c9e1256f468228b"
ACTIONS={"metrics":"get_core_metrics","traffic":"get_traffic_structure",
         "rank":"get_transaction_ranking","customers":"get_customer_profile"}
MAX_INPUT=196608
MAX_OUTPUT=48000
DOCKER="/usr/bin/docker"

def fail(code):
    return {"ok":False,"error":code}

def bounded(argv,data,seconds,env=None,cwd=None):
    # Bound the host-side reader even if a job prints forever.
    import tempfile
    with tempfile.TemporaryFile() as source:
        source.write(data);source.seek(0)
        start=time.monotonic();out=bytearray()
        with subprocess.Popen(argv,stdin=source,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              env=env,cwd=cwd,close_fds=True) as proc:
            try:
                while True:
                    left=start+seconds-time.monotonic()
                    if left<=0 or not select.select([proc.stdout],[],[],left)[0]:return fail("TIMEOUT")
                    part=os.read(proc.stdout.fileno(),8192)
                    if not part:break
                    out.extend(part)
                    if len(out)>MAX_OUTPUT:return fail("OUTPUT_LIMIT")
                if proc.wait(timeout=max(.01,start+seconds-time.monotonic())):return fail("EXEC_FAILED")
                return out.decode("utf8","replace")
            except subprocess.TimeoutExpired:
                return fail("TIMEOUT")
            finally:
                if proc.poll() is None:proc.kill()

def compute(job):
    code=job.get("code")
    if not isinstance(code,str) or not 1<=len(code)<=12000:return fail("INVALID_CODE")
    name="junru-job-"+secrets.token_hex(12)
    # The host has no mounts in the job, including the CLI, its AKs or the Docker socket.
    program="""import json,sys
req=json.load(sys.stdin)
scope={"data":req.get("data"),"__name__":"__main__"}
try:
    exec(compile(req["code"],"analysis.py","exec"),scope)
except Exception as error:
    import traceback
    lines=traceback.extract_tb(error.__traceback__)
    print("ERROR",type(error).__name__,"line",getattr(error,"lineno",None) or lines[-1].lineno)
    sys.exit(1)
"""
    image=(ROOT/"image-id").read_text().strip()
    if not re.fullmatch("sha256:[0-9a-f]{64}",image):return fail("NO_IMAGE")
    args=[DOCKER,"run","--pull=never","--name",name,"--label","junru=analysis","--rm","-i",
          "--network=none","--read-only","--user=65534:65534","--cap-drop=ALL","--security-opt=no-new-privileges",
          "--workdir=/tmp","--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
          "--memory=160m","--memory-swap=160m","--cpus=0.75","--pids-limit=24","--ulimit","nofile=64:64",
          "--ulimit","cpu=6:7","--ulimit","fsize=8388608","--log-driver=none",
          image,"python","-IBS","-c",program]
    answer=bounded(args,json.dumps(job,ensure_ascii=False).encode(),12)
    if isinstance(answer,dict):
        subprocess.run([DOCKER,"rm","--force",name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=4)
        return answer
    return dict(ok=True,stdout=answer,engine="cloud-python",network=False)

def store_job(job):
    ref=job.get("store_key","")
    if not re.fullmatch(r"[a-z0-9_-]{8,48}",ref):return fail("INVALID_STORE")
    # Credentials are stored by the vendor's own library under an isolated per-store root.
    base=ROOT/"bind"/ref
    settings=base/"workspace"/".1688-AK"/".ak_store.json"
    if job["action"]=="bind":
        base.mkdir(mode=0o700,exist_ok=True,parents=True)
        os.environ.update(HOME=str(base),AGENT_WORK_ROOT=str(base),OPENCLAW_CONFIG_DIR=str(base))
        sys.path.insert(0,str(SKILL/"scripts"))
        from capabilities.configure.service import configure_ak,validate_ak
        ak=job.get("ak")
        if not isinstance(ak,str) or len(ak)>2048 or not validate_ak(ak)[0]:return fail("INVALID_AK")
        if not configure_ak(ak)[0]:return fail("CONFIG_FAILED")
        settings.chmod(0o600)
        return dict(ok=True,configured=settings.exists())
    if job["action"]=="status":return dict(ok=True,configured=settings.is_file(),installed=(SKILL/"cli.py").exists())
    if job["action"]=="disconnect":
        settings.unlink(missing_ok=True)
        return dict(ok=True,configured=False)
    if not settings.is_file():return fail("SHOP_AUTH_REQUIRED")
    days=job.get("days",7);device=job.get("device","ALL")
    if type(days)!=int or days not in (1,7,30) or device not in ("ALL","PC","WIRELESS"):return fail("INVALID_PERIOD")
    if days==1 and job["action"]=="rank":return fail("INVALID_PERIOD")
    env={"HOME":str(base),"AGENT_WORK_ROOT":str(base),"OPENCLAW_CONFIG_DIR":str(base),
         "PATH":"/usr/bin:/bin","LANG":"C.UTF-8","PYTHONUTF8":"1","PYTHONDONTWRITEBYTECODE":"1"}
    output=bounded([sys.executable,"-B",str(SKILL/"cli.py"),ACTIONS[job["action"]],"--device",device,
                    "--date_type","RECENT_"+str(days)],b"",16,env,base)
    if isinstance(output,dict):return output
    try:
        result=json.loads(output)
        if not result.get("success"):return fail("SHOP_REQUEST_FAILED")
        data=result["data"]["data"]
        if not isinstance(data,dict):return fail("BAD_RESULT")
        if re.search('"(?:.*?token|ak|secret|authorization|password|cookie|phone|mobile|address|email|buyer_id|member_id)"\\s*:',
                     json.dumps(data),re.I):return fail("UNEXPECTED_PRIVATE_FIELDS")
        return dict(ok=True,data=data,at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
    except (ValueError,KeyError,TypeError):return fail("BAD_RESULT")

def dispatch(raw):
    if not raw or len(raw)>MAX_INPUT:return fail("SIZE_LIMIT")
    job=json.loads(raw)
    if not isinstance(job,dict):return fail("INVALID_JOB")
    action=job.get("action")
    if action=="python":return compute(job)
    if action=="health":return dict(ok=True,version=1,cli=(SKILL/"cli.py").exists(),image=(ROOT/"image-id").exists())
    if action in (*ACTIONS,"bind","status","disconnect"):return store_job(job)
    return fail("UNKNOWN_ACTION")

def main():
    os.umask(0o077)
    os.chdir(ROOT)
    directory=ROOT/"run"
    key=sys.argv[1] if len(sys.argv)==2 else None
    if key and not re.fullmatch("[a-f0-9]{32}",key):raise SystemExit(2)
    try:
        if key:
            incoming=directory/(key+".in")
            if incoming.is_symlink() or not incoming.is_file():raise SystemExit(2)
            with incoming.open("rb") as f:
                incoming.unlink()
                raw=f.read(MAX_INPUT+1)
        else:raw=sys.stdin.buffer.read(MAX_INPUT+1)
        result=dispatch(raw)
        out=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        if len(out)>65535:out=b'{"ok":false,"error":"OUTPUT_LIMIT"}'
    except Exception:
        out=b'{"ok":false,"error":"RUNNER_ERROR"}'
    if key:
        file=directory/(key+".out")
        with file.open("xb") as f:f.write(out)
        print("JUNRU_READY",key)
    else:sys.stdout.buffer.write(out+b"\n")
    for p in directory.glob("*"):
        if re.fullmatch(r"[0-9a-f]{32}\.(in|out)",p.name) and p.is_file() and time.time()-p.stat().st_mtime>900:
            p.unlink(missing_ok=True)
if __name__=="__main__":main()