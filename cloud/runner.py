"""Junru Linux worker. Transport accepts one JSON request, never a shell command."""
from pathlib import Path
import json
import os
import re
import secrets
import select
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parent
MAX_INPUT=196608
MAX_ARCHIVE=7*1024*1024
MAX_OUTPUT=48000
DOCKER="/usr/bin/docker"

def fail(code):
    return {"ok":False,"error":code}

def script_error(output):
    # Do not pass exception messages, tracebacks or prior stdout to the client.
    failed=fail("EXEC_FAILED")
    tail=bytes(output[-100:]).rstrip().split(b"\n")[-1]
    match=re.fullmatch(rb"ERROR (SyntaxError|IndentationError|TypeError|NameError|KeyError|IndexError|ValueError|AttributeError|ZeroDivisionError|ImportError|ModuleNotFoundError|AssertionError|OverflowError|UnboundLocalError) line ([1-9][0-9]{0,4})",tail)
    if match:failed.update(exception=match[1].decode("ascii"),line=int(match[2]))
    return failed


def bounded(argv,data,seconds,env=None,cwd=None,output_limit=MAX_OUTPUT):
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
                    if len(out)>output_limit:return fail("OUTPUT_LIMIT")
                if proc.wait(timeout=max(.01,start+seconds-time.monotonic())):return script_error(out)
                return out.decode("utf8","replace")
            except subprocess.TimeoutExpired:
                return fail("TIMEOUT")
            finally:
                if proc.poll() is None:proc.kill()

def compute(job):
    code=job.get("code")
    if not isinstance(code,str) or not 1<=len(code)<=12000:return fail("INVALID_CODE")
    name="junru-job-"+secrets.token_hex(12)
    # No host files or Docker socket are mounted in this job.
    program="""import json,sys
req=json.load(sys.stdin)
scope={"data":req.get("data"),"__name__":"__main__"}
try:
    exec(compile(req["code"],"analysis.py","exec"),scope)
except Exception as error:
    import traceback
    lines=traceback.extract_tb(error.__traceback__)
    line=next((f.lineno for f in reversed(lines) if f.filename=="analysis.py"),None)
    print("ERROR",type(error).__name__,"line",getattr(error,"lineno",None) or line)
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
    answer=bounded(args,json.dumps(job,ensure_ascii=False).encode(),12,
                   output_limit=MAX_ARCHIVE if job.get("entry")=="program" else 1048576 if job.get("entry")=="tables" else MAX_OUTPUT)
    if isinstance(answer,dict):
        subprocess.run([DOCKER,"rm","--force",name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=4)
        return answer
    return dict(ok=True,stdout=answer,engine="cloud-python",network=False)

def approved(raw,project=False):
    import socket
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(125 if project else 35)
        client.connect(str(ROOT/"site"/"socket"/"python.sock" if project else ROOT/"site"/"skill-socket"/"skills.sock"))
        client.sendall(raw)
        client.shutdown(socket.SHUT_WR)
        return json.loads(client.makefile("rb").read(MAX_ARCHIVE+1 if project else 1048577))

def dispatch(raw):
    if not raw or len(raw)>MAX_ARCHIVE:return fail("SIZE_LIMIT")
    job=json.loads(raw)
    if not isinstance(job,dict):return fail("INVALID_JOB")
    action=job.get("action")
    if action in ("project","shell"):return approved(raw,True)
    if len(raw)>MAX_INPUT and (action,job.get("entry")) not in (("approved","workbook"),("python","tables"),("python","program")):return fail("SIZE_LIMIT")
    if action=="python":return compute(job)
    if action=="approved":return approved(raw)
    if action=="health":return dict(ok=True,version=2,compute=(ROOT/"image-id").exists())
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
                raw=f.read(MAX_ARCHIVE+1)
        else:raw=sys.stdin.buffer.read(MAX_ARCHIVE+1)
        result=dispatch(raw)
        out=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        if len(out)>(MAX_ARCHIVE if result.get("engine") in ("cloud-python","developer") else 1048576 if result.get("engine")=="accio-cli" else 65535):out=b'{"ok":false,"error":"OUTPUT_LIMIT"}'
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
