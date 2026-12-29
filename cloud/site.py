"""Launch a private trial on an existing Docker host without public ingress.
Keep the checked-out release read-only inside the application container.
"""
from pathlib import Path
import json
import hashlib
import shutil
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.request
import socket
import tempfile

ROOT=Path.home()/"junru-worker"
SITE=ROOT/"site"
REL=Path(__file__).resolve().parents[1]
REV=REL.name
OFFLINE="junru-trial-skills"
CONNECT="junru-trial-connector"
EGRESS="junru-trial-project-egress"
BRIDGE=SITE/"connector"
DB="junru-trial-db";CALC="junru-trial-python";WEB="junru-trial-web"
PORT=17321
LABEL="junru.workspace=private-trial"
BASE="python:3.11-slim"
USER="1000:1000"
GRAPH_LOCK=REL/"cloud"/"graph-linux311.txt"
GRAPH=ROOT/"packages"/("graph311-"+hashlib.sha256(GRAPH_LOCK.read_bytes()).hexdigest()[:16])
SAFE=["--pull=never","--security-opt","no-new-privileges","--log-opt","max-size=5m","--log-opt","max-file=2"]
APP=["--user",USER,"--read-only","--cap-drop=ALL","--tmpfs=/tmp:rw,noexec,nosuid,size=64m,mode=1777",
     "-w","/srv/app","-e","PYTHONPATH=/opt/graph:/opt/packages:/srv/app","-e","PYTHONDONTWRITEBYTECODE=1","-e","PYTHONUTF8=1",
     "-v",f"{GRAPH}:/opt/graph:ro",
     "-e","JUNRU_CLOUD_SITE=1","-e","JUNRU_HOME=/state","-e",f"JUNRU_PORT={PORT}",
     "-v",f"{ROOT}/packages/site311:/opt/packages:ro","-v",f"{REL}:/srv/app:ro","-v",f"{SITE}/state:/state",
     "-v","junru-mysql-socket:/srv/mysql:ro"]
def docker(*args,quiet=False,timeout=240):
    proc=subprocess.run(["docker",*args],text=True,stdout=subprocess.PIPE if quiet else None,timeout=timeout)
    if proc.returncode:raise RuntimeError("Docker operation failed: "+args[0])
    return proc.stdout

def info(name):
    v=subprocess.run(["docker","container","inspect",name],capture_output=True,text=True)
    if v.returncode:return None
    data=json.loads(v.stdout)[0]
    if (data["Config"]["Labels"] or {}).get("junru.workspace")!="private-trial":raise RuntimeError("unmanaged name collision")
    return data

def common(name):
    return [*SAFE,"--name",name,"--label",LABEL,"--label","junru.revision="+REV,"--restart=unless-stopped"]

def prepare_graph():
    """Build an immutable overlay from pinned offline wheels before stopping any services."""
    packages=ROOT/"packages"
    flags=[*SAFE,"--network=none","--user",USER,"--cap-drop=ALL","--read-only","-e","HOME=/tmp",
           "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=160m,mode=1777","--memory=600m","--pids-limit=48"]
    def check(path):
        runtime=[*flags,"-w","/srv/app","-e","PYTHONPATH=/opt/graph:/opt/packages:/srv/app","-e","JUNRU_HOME=/tmp/check",
                 "-e","JUNRU_SQLITE=sample","-v",f"{path}:/opt/graph:ro","-v",f"{packages}/site311:/opt/packages:ro",
                 "-v",f"{REL}:/srv/app:ro",BASE,"python","-B"]
        docker("run","--rm",*runtime,"-m","pip","check")
        if os.getenv("JUNRU_LOCAL_ACCEPTED")=="1":return
        docker("run","--rm",*runtime,"-m","pytest","-q","-p","no:cacheprovider","--tb=short","tests/test_langgraph.py")
    if GRAPH.is_dir():
        check(GRAPH)
        return
    wheels=packages/"graph-wheels"
    if not wheels.is_dir():raise RuntimeError("Stage the offline graph wheels before deploying")
    with tempfile.TemporaryDirectory(dir=packages) as temp:
        target=Path(temp)/"graph"
        target.mkdir(mode=0o700)
        docker("run","--rm",*flags,"-v",f"{target}:/target","-v",f"{wheels}:/wheels:ro",
            "-v",f"{GRAPH_LOCK}:/graph.txt:ro",BASE,"python","-B","-m","pip","install",
            "--disable-pip-version-check","--no-cache-dir","--no-index","--find-links=/wheels",
            "--no-deps","--only-binary=:all:","--no-compile","--require-hashes","--target=/target",
            "--quiet","-r","/graph.txt")
        check(target)
        target.rename(GRAPH)

def provision():
    private=SITE/"private"
    private.mkdir(mode=0o700,exist_ok=True)
    secret=private/"provision"
    for sub in ("state","socket","skill-socket","ingress"):
        folder=SITE/sub
        folder.mkdir(exist_ok=True);folder.chmod(0o700)
    db=info(DB)
    if not db:
        if not secret.exists():
            with secret.open("x") as f:f.write(secrets.token_urlsafe(42))
        # The private directory is 0700. Only the MySQL and provisioning containers
        # receive a read-only bind mount, including MySQL's non-root startup user.
        secret.chmod(0o444)
        docker("run","-d",*common(DB),"--network=none","--memory=900m","--pids-limit=240",
               "-e","MYSQL_ROOT_PASSWORD_FILE=/run/provision","-v",f"{secret}:/run/provision:ro",
               "-v","junru-mysql-volume:/var/lib/mysql","-v","junru-mysql-socket:/var/run/mysqld",
               "mysql:8.4","--skip-networking","--mysqlx=OFF","--socket=/var/run/mysqld/mysqld.sock",
               "--innodb-buffer-pool-size=128M",quiet=True)
    elif not db["State"]["Running"]:docker("start",DB)
    docker("run","--rm",*SAFE,*APP,"--network=none","-v",f"{secret}:/run/provision:ro",BASE,"python","cloud/bootstrap_db.py")

def build_ui():
    js=ROOT/"packages"/"js"
    web=REL/"web"
    if (web/"package-lock.json").read_bytes()!=(js/"package-lock.json").read_bytes():raise RuntimeError("refresh UI dependencies first")
    docker("run","--rm",*SAFE,"--network=none","--user",USER,"--cap-drop=ALL","--memory=2g","--pids-limit=160",
           "-e","HOME=/tmp","-v",f"{web}:/src","-v",f"{js}/node_modules:/src/node_modules","-w","/src",
           "node:22-slim","npm","run","build")
    if not (web/"dist"/"index.html").is_file():raise RuntimeError("UI build missing")

def start_egress():
    folder=SITE/"egress"
    folder.mkdir(mode=0o700,exist_ok=True)
    folder.chmod(0o700)
    (folder/"tls.sock").unlink(missing_ok=True)
    docker("run","-d",*common(EGRESS),"--network=bridge","--user",USER,"--read-only","--cap-drop=ALL",
           "--pids-limit=32","--memory=96m","--cpus=.5","-v",f"{folder}:/srv/egress",
           "-v",f"{REL}/cloud/https_relay.py:/srv/https_relay.py:ro",BASE,"python","-IBS","/srv/https_relay.py","gateway",quiet=True)
    for _ in range(50):
        if (folder/"tls.sock").is_socket():return
        time.sleep(.1)
    raise RuntimeError("HTTPS relay did not start")

def start_sandbox(runtime):
    docker("run","-d",*common(CALC),"--network=none","--read-only","--cap-drop=ALL","--cap-add=SETUID",
        "--cap-add=SETGID","--cap-add=CHOWN","--cap-add=DAC_OVERRIDE","--cap-add=KILL","--pids-limit=32","--cpus=.75",
        "--memory=512m","--memory-swap=512m","--shm-size=256m","-v",f"{SITE}/socket:/srv/channel",
        # Keep a private IPC namespace with an explicit shared-memory mount.
        # ``--ipc=none`` removes /dev/shm entirely and breaks multiprocessing,
        # pandas and libraries which use POSIX shared memory by default.
        "--init","--ipc=private","--tmpfs=/jobs:rw,noexec,nosuid,nodev,size=192m,mode=711",
        "--tmpfs=/tmp:rw,nosuid,nodev,size=64m,mode=1777",
        "--tmpfs=/cache:rw,nosuid,nodev,size=64m,mode=1777",
        "-v","junru-shared-vm:/shared-vm",
        "-v",f"{SITE}/egress:/srv/egress:ro","-v","junru-project-deps:/environments",
        "-v",f"{REL}/cloud/project_shell.py:/srv/project_shell.py:ro",
        "-v",f"{REL}/cloud/cli_job.py:/srv/cli_job.py:ro",
        "-v",f"{REL}/cloud/https_relay.py:/srv/https_relay.py:ro",
        "-v",f"{runtime}:/opt/developer:ro",
        "-v",f"{REL}/cloud/developer_job.py:/srv/developer_job.py:ro",
        "-v",f"{REL}/cloud/developer_worker.py:/srv/developer_worker.py:ro",
        "-v",f"{REL}/cloud/sandbox.py:/srv/sandbox.py:ro",BASE,"python","-IBS","/srv/sandbox.py",quiet=True)

def office_runtime():
    fingerprint = (REL / "office" / "bundle.sha256").read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise RuntimeError("Invalid office build id")
    path = ROOT / "packages" / ("office-" + fingerprint + ".cjs")
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=fingerprint:
        raise RuntimeError("Stage the verified Office bundle before deploying")
    return path


def start_offline(source):
    docker("run","-d",*common(OFFLINE),"--network=none","--user",USER,"--read-only","--cap-drop=ALL",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777","--pids-limit=14","--cpus=.75",
        "--memory=380m","--memory-swap=380m","--ulimit","fsize=8388608","--ulimit","nofile=64:64",
        "-v",f"{SITE}/skill-socket:/srv/tasks","-v",f"{source}:/srv/approved:ro",
        "-v",f"{ROOT}/packages/site311/openpyxl:/opt/excel/openpyxl:ro",
        "-v",f"{ROOT}/packages/site311/et_xmlfile:/opt/excel/et_xmlfile:ro",
        "-v",f"{REL}/cloud/native_manifest.py:/srv/native_manifest.py:ro",
        "-v",f"{REL}/cloud/workbook_review.py:/srv/workbook_review.py:ro",
        "-v",f"{REL}/cloud/office_job.py:/srv/office_job.py:ro",
        "-v",f"{office_runtime()}:/opt/office.cjs:ro",
        "-v",f"{ROOT}/packages/developer-{REV}/node:/opt/node:ro",
        "-v",f"{REL}/cloud/skill_jobs.py:/srv/skill_jobs.py:ro",BASE,"python","-IBS","/srv/skill_jobs.py",quiet=True)

def update_worker():
    # Leave a locally customized runner untouched.
    target=ROOT/"runner.py"
    current=SITE/"active-revision"
    if target.exists() and current.is_file():
        previous=SITE/"releases"/current.read_text().strip()/"cloud"/"runner.py"
        if not previous.is_file() or previous.read_bytes()!=target.read_bytes():raise RuntimeError("Review worker changes before updating")
    pending=ROOT/("runner-"+REV+".next")
    shutil.copyfile(REL/"cloud"/"runner.py",pending)
    pending.chmod(0o700)
    os.replace(pending,target)

def start_connector():
    """Only the interface container sees the provider account. No host or database mounts."""
    if not (BRIDGE/"client"/"approved.sha256").is_file():return
    docker("run","-d",*common(CONNECT),"--user",USER,"--read-only","--cap-drop=ALL",
        "--network=bridge","--pids-limit=80","--memory=430m","--cpus=1.25",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
        "-v",f"{BRIDGE}/client:/opt/connector:ro","-v",f"{BRIDGE}/ipc:/ipc","-v",f"{BRIDGE}/identity:/identity",
        "-v",f"{REL}/cloud/connector_bridge.py:/broker.py:ro",BASE,"python","-IBS","/broker.py",quiet=True)
    for _ in range(50):
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(2)
                sock.connect(str(BRIDGE/"ipc"/"provider.sock"))
                sock.sendall(b'{"op":"status"}\n')
                if json.loads(sock.makefile("rb").readline(500))["data"]["available"]:
                    print("Isolated connector ready")
                    return
        except (OSError,ValueError,KeyError):time.sleep(.1)
    raise RuntimeError("Isolated connector did not start")

def start_web():
    docker("run","-d",*common(WEB),*APP,"-v",f"{SITE}/ingress:/srv/ingress","-v",f"{BRIDGE}/ipc:/srv/connect:ro","-v","junru-shared-vm:/srv/shared-vm","--network=host","--memory=1g","--pids-limit=150",
        "-v",f"{SITE}/socket:/srv/channel:ro","-v",f"{SITE}/skill-socket:/srv/tasks:ro",
        "-v","junru-project-deps:/srv/environments:ro",
        BASE,"python","-B","-m","backend.app",quiet=True)

def ready():
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for i in range(55):
        try:
            with http.open(f"http://127.0.0.1:{PORT}/api/health",timeout=2) as response:
                if json.load(response)["ok"]:break
        except (OSError,ValueError):pass
        time.sleep(.6)
    else:raise RuntimeError("web failed to start")
    if os.getenv("JUNRU_LOCAL_ACCEPTED")!="1":docker("exec",WEB,"python","cloud/verify_site.py")

def main():
    os.umask(0o077)
    if not re.fullmatch("[a-f0-9]{40}",REV) or REL.parent!=SITE/"releases" or os.getuid()!=1000:
        raise RuntimeError("Run from a verified revision as the deployment user")
    sys.path.insert(0,str(REL/"cloud"))
    from install_native import install
    from developer_runtime import stage
    prepare_graph()
    runtime=stage(ROOT,docker,SAFE,USER,BASE,REV)
    docker("run", "--rm", *SAFE, "--user", USER, "--read-only", "--network=none",
           "--cap-drop=ALL", "--pids-limit=14", "--memory=380m", "-e", "UV_THREADPOOL_SIZE=2",
           "-e", "LD_LIBRARY_PATH=/opt/node", "-v", f"{runtime}/node:/opt/node:ro",
           "-v", f"{office_runtime()}:/opt/office.cjs:ro", BASE, "/opt/node/node",
           "--v8-pool-size=2", "/opt/office.cjs", "--check")
    offline_source=install(ROOT)
    provision()
    build_ui()
    (BRIDGE/"ipc").mkdir(parents=True,mode=0o700,exist_ok=True)
    switch(runtime,offline_source)


def preflight():
    # Never include the independent public edge or DB in a web release.
    names=(WEB,CALC,OFFLINE,CONNECT,EGRESS)
    if len(set(names))!=len(names) or set(names)&{DB,"junru-trial-https"}:
        raise RuntimeError("reserved trial service name")
    prior={name:info(name) for name in names}
    if not prior[WEB]:
        with socket.socket() as check:check.bind(("127.0.0.1",PORT))
    return prior


def switch(runtime,offline_source):
    # Check every label before stopping anything. Preflight cannot initiate rollback.
    prior=preflight()
    old={}
    try:
        for name,previous in prior.items():
            if previous:
                backup=name+"-previous-"+secrets.token_hex(4)
                docker("stop",name)
                old[name]=name
                docker("rename",name,backup)
                old[name]=backup
        start_egress()
        start_sandbox(runtime)
        start_offline(offline_source)
        start_connector()
        start_web()
        ready()
        update_worker()
        (SITE/"active-revision").write_text(REV)
        print("LIVE",REV[:10],"127.0.0.1",PORT)
    except Exception:
        for name in prior:
            if prior[name] and (name not in old or old[name]==name):continue
            try:
                existing=info(name)
                if existing and existing["Config"]["Labels"].get("junru.revision")==REV:
                    docker("rm","--force",name)
            except Exception:
                print("Check new service",name,file=sys.stderr)
        for name in reversed(old):
            try:
                if old[name]!=name:docker("rename",old[name],name)
                docker("start",name)
            except Exception:
                print("Check previous service",old[name],file=sys.stderr)
        raise
if __name__=="__main__":main()
