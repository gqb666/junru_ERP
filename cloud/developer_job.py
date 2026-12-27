"""Developer command protocol. Project code is only run in the disposable job directory.

The web process imports the validators only. The Linux service provides the
executor; tests inject a runner for fixed, synthetic source fixtures.
"""
from __future__ import annotations
from pathlib import Path
import re
import shlex
import unicodedata

MAX_FILE=1024*1024
MAX_TREE=4*1024*1024
HIDDEN={".env",".git",".svn",".hg",".ssh",".npmrc",".netrc",".pypirc",".aws",".config",
        ".venv",".pytest_cache","node_modules","__pycache__","id_rsa","id_ed25519","secrets",
        "credentials","credentials.json","auth.json","private","database.protected","discovery.json"}
PRIVATE=(".pem",".pfx",".key",".kdbx",".p12",".keystore",".protected",".sqlite",".sqlite3",".db",
         ".cert",".crt",".jks",".kdb",".gpg",".secrets",".credentials",".exe",".dll",".so",".pyc")
UNSAFE=re.compile(r'[\x00-\x1f\x7f\\:*?"<>|]')
RESERVED=re.compile(r'^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$|^git~[0-9]+$',re.I)
# Kept as a small capability label for old API clients.  The developer tool no
# longer presents a closed command list to the model.  Commands are executed
# inside the disposable project worker, so shell syntax such as pipes,
# redirects, npm, curl and package scripts is available there as well.
COMMANDS=("任意 Shell 命令",)


def valid_path(name):
    if not isinstance(name,str) or not 0<len(name)<=240 or UNSAFE.search(name):return False
    if name.startswith("-") or unicodedata.normalize("NFC",name)!=name:return False
    for part in name.split("/"):
        test=unicodedata.normalize("NFKC",part).casefold()
        if (not test or test[-1] in " ." or test[0] in " -" or len(test.encode("utf8"))>200
            or UNSAFE.search(test) or "/" in test or RESERVED.match(test) or test in HIDDEN
            or test.startswith((".env.","secrets.","credentials.")) or test.endswith(PRIVATE)):
            return False
    return True


def validate_tree(files):
    if not isinstance(files,dict) or len(files)>4096:raise ValueError("invalid project")
    names=set()
    dirs=set()
    size=0
    for name,body in files.items():
        if not valid_path(name) or not isinstance(body,str) or "\0" in body:raise ValueError("invalid file")
        key=unicodedata.normalize("NFKC",name).casefold()
        if key in names:raise ValueError("ambiguous filename")
        parts=key.split("/")
        dirs.update("/".join(parts[:i]) for i in range(1,len(parts)))
        names.add(key)
        n=len(body.encode("utf8"))
        size+=n
        if n>MAX_FILE or size>MAX_TREE:raise ValueError("project too large")
    if names&dirs:raise ValueError("path collision")


def command(text,files):
    if not isinstance(text,str) or not 0<len(text)<=8192 or "\x00" in text:
        raise ValueError("invalid command")
    # Keep argv for the legacy Git/Python/Node fast path.  It preserves the
    # protected Git baseline and the test runtime, while all other commands
    # are handed to /bin/sh unchanged.  In particular, never reject shell
    # operators before the isolated worker gets to see them.
    try:args=shlex.split(text)
    except ValueError:raise ValueError("invalid command") from None
    if not args:raise ValueError("empty command")
    args[0]="python" if args[0]=="python3" else args[0]
    if args[0]=="git":
        if args[1:] in (["status"],["status","--short"]):return ["git","status","--short"]
        if args[1:] in (["log"],["log","--oneline"]):return ["git","log","--oneline","-1"]
        if args[1:]==["ls-files"]:return args
        if args[1:] in (["diff"],["diff","--stat"]):
            return ["git","diff","--no-ext-diff","--no-textconv","HEAD",*args[2:],"--"]
    if args[0]=="python":
        if args[1:3]==["-m","unittest"] and all(a in ("discover","-q","-v") or
            a in files and a.endswith(".py") for a in args[3:]):return args
        if args[1:3]==["-m","pytest"] and all(a in ("-q","-v","-x") or a in files and a.endswith(".py") for a in args[3:]):
            return ["python","-m","pytest","-p","no:cacheprovider",*args[3:]]
        if args[1:] in (["-m","compileall"],["-m","compileall","."]):return ["python","-m","compileall","-q","."]
        if len(args)>=2 and args[1] in files and args[1].endswith(".py"):return args
    if args[0]=="node":
        def js(path):return path in files and path.endswith((".js",".mjs",".cjs"))
        if args[1:2]==["--test"] and all(js(p) for p in args[2:]):return args
        if len(args)==3 and args[1]=="--check" and js(args[2]):return args
        if len(args)>=2 and js(args[1]):return args
    return ["/bin/sh","-c",text]


def write(root,files):
    for name,body in files.items():
        path=root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(body.encode("utf-8"))


def execute(payload,root:Path,launch):
    files=payload["files"]
    validate_tree(files)
    argv=command(payload["command"],files)
    if argv[0]=="git":
        base=payload.get("base",{})
        validate_tree(base)
        # Rebuild the exact approved baseline in a fresh, isolated Git repository.
        write(root,base)
        for args in (["init","-q"],["add","-f","--","."],
                     ["-c","user.name=Junru","-c","user.email=project@localhost",
                      "commit","-q","--allow-empty","-m","Imported working copy"]):
            code,out=launch(["git",*args],root)
            if code:return dict(exit_code=code,output=out)
        for name in sorted(base,reverse=True):
            path=root/name
            path.unlink()
            for parent in path.parents:
                if parent==root:break
                try:parent.rmdir()
                except OSError:break
    write(root,files)
    if argv[0]=="git" and argv[1]=="diff":
        # Include new files in the patch without staging their contents.
        if files.keys()-payload.get("base",{}).keys():
            code,out=launch(["git","add","-N","-f","--","."],root)
            if code:return dict(exit_code=code,output=out)
    code,out=launch(argv,root)
    return dict(exit_code=code,output=out)
