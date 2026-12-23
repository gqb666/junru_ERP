"""A networkless CPU-limited analysis service for the container deployment.

Only the socket directory is shared with the web service. No application code,
tokens, web state, database connection, CLI, or Docker socket are mounted.
"""
import json, os, re, resource, select, signal, socket, subprocess, sys, time
from pathlib import Path

SOCKET=Path("/srv/channel/python.sock")
ENTRY="""import sys,json
r=json.load(sys.stdin)
v={"__name__":"__main__","data":r.get("data")}
try:
    exec(compile(r["code"],"analysis.py","exec"),v)
except Exception as error:
    import traceback
    line=next((f.lineno for f in reversed(traceback.extract_tb(error.__traceback__)) if f.filename=="analysis.py"),None)
    print("ERROR",type(error).__name__,"line",getattr(error,"lineno",None) or line)
    sys.exit(1)
"""

def restrict():
    os.setgroups([])
    os.setgid(65534)
    os.setuid(65534)
    resource.setrlimit(resource.RLIMIT_CPU,(5,6))
    resource.setrlimit(resource.RLIMIT_NOFILE,(32,32))
    resource.setrlimit(resource.RLIMIT_NPROC,(1,1))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    resource.setrlimit(resource.RLIMIT_FSIZE,(0,0))

def job(raw):
    body=json.loads(raw)
    if body.get("action") in ("project","shell"):
        if "/srv" not in sys.path:sys.path.insert(0,"/srv")
        import developer_worker
        return developer_worker.job(body)
    tables=body.get("entry") in ("tables","program")
    if len(raw)>196608 and not tables:return dict(ok=False,error="SIZE_LIMIT")
    if not isinstance(body.get("code"),str) or not 1<=len(body["code"])<=12000:return dict(ok=False,error="INVALID_CODE")
    limit=time.monotonic()+10
    proc=subprocess.Popen([sys.executable,"-IBS","-c",ENTRY],env={"LANG":"C.UTF-8"},cwd="/",
          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True,preexec_fn=restrict)
    try:
        proc.stdin.write(raw);proc.stdin.close()
        out=bytearray()
        while True:
            timeout=limit-time.monotonic()
            if timeout<=0 or not select.select([proc.stdout],[],[],timeout)[0]:return dict(ok=False,error="TIMEOUT")
            b=os.read(proc.stdout.fileno(),4096)
            if not b:break
            out.extend(b)
            if len(out)>(7*1024*1024 if body.get("entry")=="program" else 1048576 if tables else 48000):return dict(ok=False,error="OUTPUT_LIMIT")
        if proc.wait(timeout=max(.01,limit-time.monotonic())):
            # Only report the error category and script position. Never emit stderr,
            # exception text, user data or a partial stdout stream on failure.
            failed=dict(ok=False,error="EXEC_FAILED")
            tail=bytes(out[-100:]).rstrip().split(b"\n")[-1]
            match=re.fullmatch(rb"ERROR (SyntaxError|IndentationError|TypeError|NameError|KeyError|IndexError|ValueError|AttributeError|ZeroDivisionError|ImportError|ModuleNotFoundError|AssertionError|OverflowError|UnboundLocalError) line ([1-9][0-9]{0,4})",tail)
            if match:failed.update(exception=match[1].decode("ascii"),line=int(match[2]))
            return failed
        return dict(ok=True,engine="cloud-python",network=False,stdout=out.decode("utf8","replace"))
    finally:
        if proc.poll() is None:proc.kill()
        proc.wait()

def main():
    os.umask(0o077)
    SOCKET.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
        listener.bind(str(SOCKET));os.chown(SOCKET,1000,1000);listener.listen(4)
        while True:
            sock,_=listener.accept()
            with sock:
                sock.settimeout(12)
                try:
                    raw=sock.makefile("rb").read(7*1024*1024+1)
                    result=job(raw) if len(raw)<=7*1024*1024 else dict(ok=False,error="SIZE_LIMIT")
                except Exception:result=dict(ok=False,error="EXEC_FAILED")
                try:sock.sendall(json.dumps(result,ensure_ascii=False).encode("utf8"))
                except OSError:pass
if __name__=="__main__":main()
