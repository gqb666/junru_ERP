"""Command worker, only mounted inside Junru's networkless Linux compute container.

There is no RPC for host executables, environment variables or mounts. The
shared execution directory is mounted only inside this isolated container and
survives between authorized commands. Only text leaves this process.
"""
import base64
import json
import os
from pathlib import Path
import resource
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zlib

from developer_job import execute

UID=62038
RUNTIME=Path("/opt/developer")
WORK=Path("/jobs")


def restrict(install=False):
    os.setgroups([])
    os.setgid(UID)
    os.setuid(UID)
    for key,value in ((resource.RLIMIT_CPU,40 if install else 8),(resource.RLIMIT_NOFILE,96),(resource.RLIMIT_NPROC,24),
                      (resource.RLIMIT_CORE,0),(resource.RLIMIT_FSIZE,180*1024**2 if install else 8388608)):
        resource.setrlimit(key,(value,value))


def owned(root):
    for path in [root,*root.rglob("*")]:
        if path.is_symlink():raise ValueError("unexpected symlink")
        os.chown(path,UID,UID,follow_symlinks=False)


def reap():
    # Namespace guard: this must never target a host PID. The sandbox processes
    # one request at a time, and only development jobs have this numeric UID.
    if not Path("/.dockerenv").exists() or os.getuid()!=0 or not WORK.is_mount():
        raise RuntimeError("developer worker requires a private container")
    for _ in range(12):
        pids=[]
        for info in Path("/proc").glob("[0-9]*/status"):
            try:
                text=info.read_text(errors="replace")
                if f"Uid:\t{UID}\t" in text and "State:\tZ" not in text:pids.append(int(info.parent.name))
            except OSError:continue
        if not pids:return
        for pid in pids:
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
        time.sleep(.01)
    raise RuntimeError("failed to drain developer workers")


def launch(argv,root,deadline,input_bytes=None):
    owned(root)
    temp_root=Path(tempfile.mkdtemp(dir=WORK,prefix="tmp-"))
    owned(temp_root)
    (temp_root/"cache").mkdir(mode=0o700)
    owned(temp_root/"cache")
    env={"LANG":"C.UTF-8","PATH":"/opt/developer/tools/bin:/opt/developer/git:/opt/developer/node:/usr/local/bin:/usr/bin:/bin",
         "HOME":str(temp_root),"TMPDIR":str(temp_root),"TEMP":str(temp_root),"TMP":str(temp_root),
         "XDG_CACHE_HOME":str(temp_root/"cache"),"PIP_CACHE_DIR":str(temp_root/"cache"),
         "LD_LIBRARY_PATH":"/opt/developer/tools/lib:/opt/developer/git:/opt/developer/node",
         "PYTEST_DISABLE_PLUGIN_AUTOLOAD":"1","GIT_CONFIG_NOSYSTEM":"1",
         "GIT_CONFIG_GLOBAL":"/dev/null","GIT_TERMINAL_PROMPT":"0","GIT_TEMPLATE_DIR":"/nonexistent"}
    if argv[0]=="python":
        command=[sys.executable,"-B","-s",*argv[1:]]
        if argv[1:3]==["-m","pytest"]:env["PYTHONPATH"]=str(RUNTIME/"test")
    elif argv[0]=="git":
        d=RUNTIME/"git"
        command=[str(d/"loader"),"--library-path",str(d),str(d/"git"),
                 "-c","core.hooksPath=/dev/null","-c","core.quotepath=false","-c","commit.gpgsign=false",*argv[1:]]
    elif argv[0]=="node":
        env.update(LD_LIBRARY_PATH=str(RUNTIME/"node"),NODE_DISABLE_COLORS="1")
        command=[str(RUNTIME/"node"/"node"),"--max-old-space-size=80",*argv[1:]]
    elif argv[0] in ("/bin/sh", "sh") and len(argv)==3 and argv[1]=="-c":
        # The project tool deliberately accepts arbitrary shell syntax.  It
        # still runs in this disposable worker with the same UID, limits and
        # networkless environment as the interpreter fast paths above.
        command=["/bin/sh","-c",argv[2]]
    else:raise ValueError("unknown interpreter")
    # An unlinked, per-command file on tmpfs avoids a blocked input pipe
    # and keeps the selected rows outside the persistent project copy.
    with tempfile.TemporaryFile(dir=WORK) as stream:
        if input_bytes is not None:
            stream.write(input_bytes)
            stream.seek(0)
        proc=subprocess.Popen(command,cwd=root,env=env,start_new_session=True,preexec_fn=restrict,
            stdin=stream if input_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    out=bytearray()
    try:
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0 or not select.select([proc.stdout],[],[],remaining)[0]:
                return 124,"执行超时，请检查程序。"
            part=os.read(proc.stdout.fileno(),8192)
            if not part:break
            out.extend(part)
            if len(out)>60000:return 125,out[:59000].decode("utf8","replace")+"\n输出过长，已停止。"
        code=proc.wait(timeout=max(.01,deadline-time.monotonic()))
        return code,out.decode("utf8","replace").replace(str(root),".")
    except subprocess.TimeoutExpired:return 124,"执行超时，请检查程序。"
    finally:
        if proc.poll() is None:proc.kill()
        proc.wait()
        proc.stdout.close()
        shutil.rmtree(temp_root,ignore_errors=True)
        reap()


def job(request,on_chunk=None):
    reap()
    dec=zlib.decompressobj()
    raw=dec.decompress(base64.b64decode(request["payload"],validate=True),24*1024*1024)
    if not dec.eof or dec.unused_data:raise ValueError("invalid project")
    data=json.loads(raw)
    if request.get("action")=="shell":
        if "cli" in data:
            from cli_job import run
            return run(data)
        from project_shell import run
        return run(data,on_chunk=on_chunk)
    deadline=time.monotonic()+12
    started=time.monotonic()
    usage_before=resource.getrusage(resource.RUSAGE_CHILDREN)
    with tempfile.TemporaryDirectory(dir=WORK,prefix="repo-") as folder:
        value=json.dumps(data["input"],ensure_ascii=False,allow_nan=False).encode("utf8") if "input" in data else None
        result=execute(data,Path(folder),lambda argv,root:launch(argv,root,deadline,value))
    after=resource.getrusage(resource.RUSAGE_CHILDREN)
    result["metrics"]=dict(duration_ms=max(0,int((time.monotonic()-started)*1000)),
                           cpu_ms=max(0,int((after.ru_utime+after.ru_stime-usage_before.ru_utime-usage_before.ru_stime)*1000)),
                           memory_kb=max(0,int(after.ru_maxrss)))
    return dict(ok=True,engine="developer",network=False,**result)
