"""Workspace CLI packages. Only used inside the existing isolated developer worker."""
import base64
from importlib import metadata
import json
import os
from pathlib import Path
import re
import resource
import shutil
import sys
import tempfile
import time

import project_shell as shell
from developer_worker import RUNTIME, WORK, owned, reap
from developer_job import valid_path

COMMAND = re.compile(r"[A-Za-z0-9][\w.+-]{0,99}", re.ASCII)
NPM = re.compile(r"(?:@[a-z0-9][a-z0-9._-]{0,63}/)?[a-z0-9][a-z0-9._-]{0,99}")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,79}")
NODE = str(RUNTIME / "node" / "node")
NPM_MAIN = str(RUNTIME / "node" / "npm" / "bin" / "npm-cli.js")
MAX_BYTES = 512 * 1024**2


def _metrics(start, before):
    after=resource.getrusage(resource.RUSAGE_CHILDREN)
    return dict(duration_ms=max(0,int((time.monotonic()-start)*1000)),
                cpu_ms=max(0,int((after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime)*1000)),
                memory_kb=max(0,int(after.ru_maxrss)))


def public(meta):
    return dict(manager=meta["manager"], package=meta["package"], version=meta["version"],
                commands=sorted(meta["bins"]))


def catalog(base):
    return [json.loads(path.read_text(encoding="utf8"))
            for path in sorted(base.glob("pkg-*/active/cli.json"))]


def npm_install(stage, package, version, until):
    spec = package + ("@" + version if version else "")
    with tempfile.TemporaryDirectory(dir=stage) as path:
        cwd = Path(path)
        owned(cwd)
        argv = [NODE, "--max-old-space-size=180", NPM_MAIN, "install", "--prefix=.",
                "--ignore-scripts", "--no-bin-links", "--no-audit", "--no-fund", "--no-save",
                "--package-lock=false", "--fetch-retries=1", "--fetch-timeout=20000",
                "--registry=https://registry.npmjs.org/", "--loglevel=error", spec]
        code, output = shell.launch(argv, cwd, until, online=True, installer=True)
        if code:
            raise ValueError(output[-1500:] or "npm 安装失败。")
        modules = cwd / "node_modules"
        if not modules.is_dir() or modules.is_symlink():
            raise ValueError("没有安装结果。")
        total = 0
        for item in [modules, *modules.rglob("*")]:
            if item.is_symlink() or not (item.is_dir() or item.is_file()):
                raise ValueError("包中含有不支持的链接或特殊文件。")
            if item.is_file():
                total += item.stat().st_size
                if total > MAX_BYTES:
                    raise ValueError("安装包过大。")
            os.chown(item, 0, 0)
            item.chmod(0o555 if item.is_dir() else 0o444)
        folder = modules / package
        info = json.loads((folder / "package.json").read_text(encoding="utf8"))
        if info.get("name") != package or not VERSION.fullmatch(info.get("version", "")):
            raise ValueError("未核对到 npm 包名和版本。")
        declared = info.get("bin", {})
        if isinstance(declared, str):
            declared = {package.split("/")[-1]: declared}
        bins = {}
        for name, relative in declared.items():
            entry = (folder / relative).resolve()
            if COMMAND.fullmatch(name) and entry.is_relative_to(folder) and entry.is_file():
                bins[name] = entry.relative_to(cwd).as_posix()
        target = stage / "active"
        target.mkdir(mode=0o711)
        modules.rename(target / "node_modules")
        return info["version"], bins


def pip_install(stage, package, version, until):
    spec = package + ("==" + version if version else "")
    code, message = shell.install(stage, [spec], until)
    if code:
        raise ValueError(message)
    libs = stage / "active" / "libs"
    dist = next((d for d in metadata.distributions(path=[str(libs)])
                 if shell.norm(d.name) == shell.norm(package)), None)
    if dist is None:
        raise ValueError("未核对到 Python 包版本。")
    bins = {entry.name: "libs/bin/" + entry.name for entry in dist.entry_points
            if entry.group == "console_scripts" and COMMAND.fullmatch(entry.name)
            and (libs / "bin" / entry.name).is_file()}
    return dist.version, bins


def install(base, data, until):
    from hashlib import sha256
    manager = data["manager"]
    package = data["package"]
    version = data.get("version", "")
    if manager not in ("pip", "npm") or (version and not VERSION.fullmatch(version)):
        raise ValueError("请检查安装方式或版本。")
    if not (NPM if manager == "npm" else COMMAND).fullmatch(package):
        raise ValueError("请填写有效的包名。")
    key = shell.norm(package) if manager == "pip" else package
    path = "pkg-" + sha256((manager + ":" + key).encode()).hexdigest()
    folder = base / path
    folder.mkdir(mode=0o711, exist_ok=True)
    folder.chmod(0o711)
    target = folder / "active"
    old = folder / "previous"
    if old.exists() and not target.exists():
        old.rename(target)
    if old.exists():
        shutil.rmtree(old)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        stage = Path(temp)
        stage.chmod(0o711)
        build = pip_install if manager == "pip" else npm_install
        result, bins = build(stage, package, version, until)
        if not bins:
            raise ValueError("此包未提供 CLI 命令。请使用提供控制台入口的发行包。")
        if version and result != version:
            raise ValueError("安装结果与请求版本不符。")
        meta = dict(package=package, manager=manager, version=result, bins=bins, path=path)
        new = stage / "active"
        (new / "cli.json").write_text(json.dumps(meta), encoding="utf8")
        (new / "cli.json").chmod(0o600)
        new.chmod(0o711)
        if target.exists():
            target.rename(old)
        try:
            new.rename(target)
        except OSError:
            if old.exists():
                old.rename(target)
            raise
        if old.exists():
            shutil.rmtree(old)
        return public(meta)


def execute(base, data, until):
    name = data["command"]
    args = data.get("args", [])
    if not COMMAND.fullmatch(name) or not isinstance(args, list) or len(args) > 100 or not all(
            isinstance(arg, str) and len(arg) <= 4096 and "\x00" not in arg for arg in args):
        raise ValueError("请核对 CLI 命令名称和参数列表。")
    choices = [m for m in catalog(base) if name in m["bins"]
               and all(not data.get(k) or data[k] == m[k] for k in ("package", "manager"))]
    if len(choices) != 1:
        raise ValueError("未找到唯一命令，请用 list_cli 核对命令及所属包。")
    meta = choices[0]
    active = base / meta["path"] / "active"
    entry = (active / meta["bins"][name]).resolve()
    if not entry.is_relative_to(active) or not entry.is_file():
        raise ValueError("找不到已安装的命令文件。")
    env = active / "libs"
    argv = ([sys.executable, "-B"] if meta["manager"] == "pip" else [NODE, "--max-old-space-size=150"])
    online = data.get("network", False)
    inputs = data.get("files", {})
    if type(online) is not bool:
        raise ValueError("联网参数无效。")
    cwd = shell.workspace_path(data)
    cwd.mkdir(mode=0o711, parents=True, exist_ok=True)
    for filename, body in inputs.items():
        if not valid_path(filename):
            raise ValueError("输入文件路径无效。")
        item = cwd / filename
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_bytes(base64.b64decode(body, validate=True))
    owned(cwd)
    code, output = shell.launch([*argv, str(entry), *args], cwd, until, online,
                                data.get("stdin", "").encode("utf8"), env)
    files = shell.exports(cwd, data) if code == 0 else []
    return code, output.replace(str(active), "[CLI]"), files


def run(data):
    reap()
    started=time.monotonic()
    usage_before=resource.getrusage(resource.RUSAGE_CHILDREN)
    if not re.fullmatch("[a-f0-9]{64}", data["environment"]):
        raise ValueError("invalid workspace")
    shell.ROOT.chmod(0o711)
    base = shell.ROOT / data["environment"]
    base.mkdir(mode=0o711, exist_ok=True)
    base.chmod(0o711)
    for old in base.glob("pkg-*/previous"):
        if not (old.parent / "active").exists():
            old.rename(old.parent / "active")
    until = time.monotonic() + 105
    action = data["cli"]
    result = dict(ok=True, engine="cli", exit_code=0, output="", files=[],
                  metrics={},network=action == "install" or data.get("network", False))
    try:
        if action == "install":
            result["installed"] = install(base, data, until)
        elif action == "run":
            result["exit_code"], result["output"], result["files"] = execute(base, data, until)
        elif action == "list":
            result["items"] = [public(x) for x in catalog(base)]
        else:
            raise ValueError("未知 CLI 操作。")
    except ValueError as exc:
        message = str(exc).replace(str(base), "[工作区]")
        result.update(exit_code=1, output=message[:1800])
    result["metrics"]=_metrics(started,usage_before)
    return result
