"""Shared persistent shell inside Junru's isolated execution container."""
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
try:
    import resource
except ImportError:  # pragma: no cover - the worker itself runs on Linux
    resource=None
import select
import shutil
import subprocess
import sys
import tempfile
import time
import zlib

from developer_job import validate_tree,valid_path,write
from developer_worker import owned,restrict,reap,UID,WORK,RUNTIME

ROOT=Path("/environments")
# One persistent work directory is shared by every authorized employee. The
# sandbox container remains isolated from the host, while scripts, generated
# files and installed dependencies survive the next agent call.
SHARED_WORKSPACE=Path("/shared-vm")
# When a model-authored script forgets to list ``outputs``, discover only
# changed deliverable files. Source files and logs remain in the shared
# project and are never turned into download cards.
ARTIFACT_SUFFIXES={".pptx",".docx",".xlsx",".pdf",".zip",".html",".csv",".png",".jpg",".jpeg"}
PRIMARY_SUFFIXES={".pptx",".docx",".xlsx",".pdf",".zip"}
MAX_AUTO_EXPORTS=10
PACKAGE=re.compile(r"[A-Za-z0-9][a-zA-Z0-9._-]{0,99}(?:==[a-zA-Z0-9.+_-]{1,80})?")
# Never install an arbitrary import name reported by a running script.
IMPORTS={"PIL":"pillow","yaml":"pyyaml","bs4":"beautifulsoup4","sklearn":"scikit-learn",
         "dateutil":"python-dateutil","cv2":"opencv-python-headless","docx":"python-docx",
         "pptx":"python-pptx","fitz":"pymupdf","dotenv":"python-dotenv","Crypto":"pycryptodome"}
IMPORTS.update({k:k for k in ("openpyxl pandas numpy requests httpx scipy xlrd xlwt xlsxwriter lxml matplotlib "
                              "tabulate reportlab pdfplumber pymupdf polars duckdb sqlalchemy pypdf seaborn "
                              "jinja2 pythonjsonlogger chardet pytest rich tenacity pytz tqdm charset_normalizer").split()})


def workspace_path(data):
    """Resolve the per-member/per-conversation checkout inside the VM.

    The application signs this key from the authenticated member, folder,
    project and conversation.  A malformed or missing key must never fall
    back to the old process-wide directory because that would let two chats
    overwrite each other's source files.
    """
    key=data.get("workspace")
    if not isinstance(key,str) or not re.fullmatch(r"[a-f0-9]{64}",key):
        raise ValueError("invalid workspace")
    return SHARED_WORKSPACE/key


def _metrics(start, before):
    if resource is None or before is None:
        return dict(duration_ms=max(0,int((time.monotonic()-start)*1000)),cpu_ms=None,memory_kb=None)
    after=resource.getrusage(resource.RUSAGE_CHILDREN)
    return dict(duration_ms=max(0,int((time.monotonic()-start)*1000)),
                cpu_ms=max(0,int((after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime)*1000)),
                memory_kb=max(0,int(after.ru_maxrss)))


@contextmanager
def proxy(online):
    if not online:
        yield {}
        return
    process=subprocess.Popen([sys.executable,"-IBS","/srv/https_relay.py","project"],stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={"LANG":"C.UTF-8"})
    try:
        if not select.select([process.stdout],[],[],4)[0]:raise ValueError("relay not ready")
        port=int(process.stdout.readline())
        url=f"http://127.0.0.1:{port}"
        yield {"HTTP_PROXY":url,"http_proxy":url,"HTTPS_PROXY":url,"https_proxy":url,
               "NODE_USE_ENV_PROXY":"1"}
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def launch(argv,cwd,until,online=False,input_bytes=None,packages=None,installer=False,on_chunk=None):
    started=time.monotonic()
    usage_before=resource.getrusage(resource.RUSAGE_CHILDREN) if resource else None
    temp_root=Path(tempfile.mkdtemp(dir=WORK,prefix="tmp-"))
    owned(temp_root)
    (temp_root/"cache").mkdir(mode=0o700)
    owned(temp_root/"cache")
    env=dict(PATH="/opt/developer/tools/bin:/opt/developer/git:/opt/developer/node:/usr/local/bin:/usr/bin:/bin",
             HOME=str(temp_root),LANG="C.UTF-8",TMPDIR=str(temp_root),TEMP=str(temp_root),TMP=str(temp_root),
             XDG_CACHE_HOME=str(temp_root/"cache"),PIP_CACHE_DIR=str(temp_root/"cache"),
             LD_LIBRARY_PATH="/opt/developer/tools/lib:/opt/developer/git:/opt/developer/node",
             PYTHONDONTWRITEBYTECODE="1",PYTHONNOUSERSITE="1",GIT_CONFIG_NOSYSTEM="1",
             GIT_CONFIG_GLOBAL="/dev/null",PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",NODE_DISABLE_COLORS="1")
    if argv[0] == str(RUNTIME / "node" / "node"):
        env.update(PATH="/opt/developer/tools/bin:/opt/developer/node:" + env["PATH"], LD_LIBRARY_PATH="/opt/developer/tools/lib:/opt/developer/node:/opt/developer/git")
    if not installer:
        env.update(PYTHONPATH=":".join([str(packages),str(RUNTIME/"test")]),
                   PATH="/opt/developer/tools/bin:/opt/developer/node:"+env["PATH"],LD_LIBRARY_PATH="/opt/developer/tools/lib:/opt/developer/node:/opt/developer/git")
    with proxy(online) as routing,tempfile.TemporaryFile(dir=WORK) as stdin:
        if input_bytes is not None:
            stdin.write(input_bytes)
            stdin.seek(0)
        proc=subprocess.Popen(argv,cwd=cwd,env={**env,**routing},stdin=stdin,start_new_session=True,preexec_fn=lambda:restrict(installer),
                              stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        out=bytearray()
        truncated=False
        max_out=131072
        head_keep=24576
        tail_keep=81920
        try:
            while True:
                left=until-time.monotonic()
                if left<=0 or not select.select([proc.stdout],[],[],left)[0]:return 124,"执行超时"
                block=os.read(proc.stdout.fileno(),8192)
                if not block:break
                if on_chunk is not None:
                    try:
                        chunk_text = block.decode("utf8","replace").replace(str(cwd),".")
                        if packages:
                            chunk_text = chunk_text.replace(str(packages),"[环境]")
                        on_chunk(chunk_text)
                    except Exception:
                        pass
                if not truncated:
                    out.extend(block)
                    if len(out)>max_out:
                        truncated=True
                        head=bytes(out[:head_keep])
                        tail=bytearray(out[-tail_keep:])
                        out=tail
                else:
                    out.extend(block)
                    if len(out)>tail_keep*2:
                        del out[:-tail_keep]
            try:rc=proc.wait(timeout=max(.01,until-time.monotonic()))
            except subprocess.TimeoutExpired:return 124,"执行超时"
            if truncated:
                text=(head.decode("utf8","replace")
                      +"\n...[输出较长，已保留首尾内容]...\n"
                      +bytes(out[-tail_keep:]).decode("utf8","replace"))
            else:
                text=out.decode("utf8","replace")
            return rc,text.replace(str(cwd),".").replace(str(packages) if packages else "/environments","[环境]")
        finally:
            if proc.poll() is None:proc.kill()
            proc.wait()
            proc.stdout.close()
            reap()
            shutil.rmtree(temp_root,ignore_errors=True)


def norm(p):
    return re.sub("[-_.]+","-",p.split("==")[0]).lower()


def requirements(files):
    return {norm(v):v for line in files.get("requirements.txt","").splitlines()
            if PACKAGE.fullmatch(v:=line.split("#",1)[0].strip())}


def install(base,requests,until,probe=""):
    active=base/"active"
    pinned=json.loads((active/"pins.json").read_text()) if (active/"pins.json").is_file() else {}
    for req in requests:
        if not PACKAGE.fullmatch(req):raise ValueError("invalid package")
        pinned[norm(req)]=req
    with tempfile.TemporaryDirectory(dir=base) as folder:
        cwd=Path(folder)
        owned(cwd)
        argv=[sys.executable,"-I","-m","pip","--disable-pip-version-check","--no-input","--no-cache-dir",
              "install","-q","--index-url","https://pypi.org/simple","--no-compile",
              "--target=libs","--ignore-installed","--timeout=30","--retries=2",*pinned.values()]
        rc,output=launch(argv,cwd,until,online=True,installer=True)
        if rc:return rc,output[-2000:]
        libs=cwd/"libs"
        if not libs.is_dir() or libs.is_symlink():return 1,"缺少安装结果"
        # Seal the completed tree before any imports. User jobs never own an
        # installed environment or the parent where another project is stored.
        for file in [libs,*libs.rglob("*")]:
            if file.is_symlink() or not (file.is_dir() or file.is_file()):return 1,"依赖中存在不支持的文件"
            os.chown(file,0,0)
            file.chmod(0o555 if file.is_dir() else 0o444)
        if sum(x.stat().st_size for x in libs.rglob("*") if x.is_file())>512*1024**2:return 1,"项目依赖超过容量"
        os.chown(cwd,0,0)
        cwd.chmod(0o711)
        with tempfile.TemporaryDirectory(dir=WORK) as check:
            owned(Path(check))
            rc,output=launch(["python","-m","pip","check"],Path(check),until,packages=libs)
            if rc:return rc,output[-2000:]
            if probe:
                rc,output=launch(["python","-c","import importlib,sys; importlib.import_module(sys.argv[1])",probe],
                                 Path(check),until,packages=libs)
                if rc:return rc,output[-2000:]
        from importlib import metadata
        pins={norm(d.name):f"{d.name}=={d.version}" for d in metadata.distributions(path=[str(libs)])}
        if not set(pinned)<=pins.keys() or not all(PACKAGE.fullmatch(v) for v in pins.values()):return 1,"依赖版本未核对"
        # Keep only immutable wheels and the resolved version manifest.
        stage=base/"next"
        stage.mkdir(mode=0o700)
        libs.rename(stage/"libs")
        (stage/"pins.json").write_text(json.dumps(pins))
        stage.chmod(0o711)
        if active.exists():active.rename(base/"previous")
        stage.rename(active)
        return 0,"已验证安装 "+"、".join(pins[norm(req)] for req in requests)


def materialize(cwd, files, data):
    write(cwd, files)
    resources = data.get("skill_files", {})
    if resources:
        root = cwd / "skill"
        root.mkdir()
        for name, encoded in resources.items():
            if not valid_path(name):
                raise ValueError("invalid skill asset")
            destination = root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as stream:
                stream.write(base64.b64decode(encoded, validate=True))
    owned(cwd)


def run(data,on_chunk=None):
    reap()
    started=time.monotonic()
    usage_before=resource.getrusage(resource.RUSAGE_CHILDREN) if resource else None
    if not re.fullmatch("[a-f0-9]{64}",data["environment"]):raise ValueError("invalid project")
    cwd=workspace_path(data)
    files=data["files"]
    validate_tree(files)
    ROOT.chmod(0o711)
    base=ROOT/data["environment"]
    base.mkdir(mode=0o711,exist_ok=True)
    base.chmod(0o711)
    active=base/"active"
    previous=base/"previous"
    if previous.exists() and not active.exists():previous.rename(active)
    for folder in (base/"next",previous):
        if folder.is_dir():shutil.rmtree(folder)
    online=data.get("network",False)
    if type(online) is not bool:raise ValueError("invalid network mode")
    command=data["command"]
    if not 0<len(command)<=120000 or "\x00" in command:raise ValueError("bad command")
    until=time.monotonic()+180
    changes=[]
    output_files=[]
    deps=data.get("packages",[])
    if deps:
        rc,output=install(base,deps,until)
        if rc:
            versions=json.loads((active/"pins.json").read_text()) if active.exists() else {}
            return dict(ok=True,engine="developer",exit_code=rc,output=output,network=online,installed=[],
                        versions=versions,files=[],metrics=_metrics(started,usage_before))
        changes=deps
    input_bytes=json.dumps(data["input"],ensure_ascii=False).encode() if "input" in data else None
    argv=["/bin/sh","-c",command]
    cwd.mkdir(mode=0o711,exist_ok=True)
    owned(cwd)
    materialize(cwd, files, data)
    before=_workspace_snapshot(cwd)
    rc,output=launch(argv,cwd,until,online,input_bytes,active/"libs",on_chunk=on_chunk)
    if rc and data.get("repair") and re.fullmatch(r"python3? (?:[\w./-]+\.py|-m (?:pytest|unittest)(?: [\w./-]+)*)",command):
        match=re.search(r"ModuleNotFoundError: No module named '([a-zA-Z_]\w*)'",output)
        if match:
            name=match[1]
            reqs=requirements(files)
            dist=IMPORTS.get(name)
            req=reqs.get(norm(dist or name),dist)
            if req and not any(f in files for f in (name+".py",name+"/__init__.py")):
                fail,msg=install(base,[req],until,name)
                if fail:output+="\n安装未成功，原环境已保留。\n"+msg
                else:
                    changes.append(req)
                    materialize(cwd, files, data)
                    rc,output=launch(argv,cwd,until,False,input_bytes,active/"libs")
                    if not rc:output_files=exports(cwd,data,before)
    if not rc and not output_files:output_files=exports(cwd,data,before)
    versions=json.loads((active/"pins.json").read_text()) if active.exists() else {}
    return dict(ok=True,engine="developer",exit_code=rc,output=output,network=online,installed=changes,
                versions=versions,files=output_files,metrics=_metrics(started,usage_before))


def _workspace_snapshot(cwd):
    state={}
    for file in cwd.rglob("*"):
        if not file.is_file() or file.is_symlink():continue
        try:
            rel=file.relative_to(cwd).as_posix(); info=file.stat()
        except (OSError,ValueError):continue
        state[rel]=(info.st_size,info.st_mtime_ns,info.st_ino)
    return state


def _auto_outputs(cwd,before):
    changed=[]
    for file in cwd.rglob("*"):
        if not file.is_file() or file.is_symlink() or file.suffix.lower() not in ARTIFACT_SUFFIXES:continue
        try:
            rel=file.relative_to(cwd).as_posix(); info=file.stat()
        except (OSError,ValueError):continue
        old=before.get(rel)
        if old is None or old != (info.st_size,info.st_mtime_ns,info.st_ino):
            changed.append((info.st_mtime_ns,rel))
    # If an office deliverable exists, preview images and intermediate files
    # are supporting material rather than extra download cards.
    primary=[item for item in changed if Path(item[1]).suffix.lower() in PRIMARY_SUFFIXES]
    chosen=primary or changed
    return [rel for _,rel in sorted(chosen,reverse=True)[:MAX_AUTO_EXPORTS]]


def exports(cwd,data,before=None):
    output=[]
    total=0
    names=list(data.get("outputs",[]))
    if not names and before is not None:
        names=_auto_outputs(cwd,before)
    for name in names:
        if not valid_path(name):raise ValueError("invalid output")
        file=cwd/name
        if not file.resolve().is_relative_to(cwd) or file.is_symlink() or not file.is_file():continue
        info=file.stat()
        total+=info.st_size
        if total>16*1024**2 or info.st_nlink!=1 or info.st_uid!=UID:raise ValueError("invalid result")
        output.append(dict(name=file.name,body=base64.b64encode(file.read_bytes()).decode()))
    return output
