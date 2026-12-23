"""Publish a reviewed local Git commit as a read-only seed for named developers.

Run from the service account's trusted terminal. This is intentionally not an
HTTP upload, URL fetch, Git clone prompt or command selected by a model.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from cloud.developer_job import validate_tree,valid_path,MAX_FILE,MAX_TREE


def snapshot(directory,commit="HEAD"):
    if not re.fullmatch("HEAD|[a-f0-9]{40}",commit):raise ValueError("use HEAD or a full commit id")
    root=Path(directory).resolve(strict=True)
    def git(*argv,stdin=None):
        env={k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0",GIT_NO_REPLACE_OBJECTS="1",GIT_NO_LAZY_FETCH="1")
        return subprocess.run(["git","-C",str(root),"--no-pager",*argv],input=stdin,env=env,
                              stdout=subprocess.PIPE,check=True,timeout=60).stdout
    revision=git("rev-parse","--verify",commit+"^{commit}").decode("ascii").strip()
    if not re.fullmatch("[0-9a-f]{40,64}",revision):raise ValueError("invalid commit id")
    stream=git("ls-tree","--full-tree","-r","-z","-l",revision)
    entries=[]
    skipped=[]
    total=0
    for entry in stream.split(b"\0"):
        if not entry:continue
        meta,path=entry.split(b"\t",1)
        mode,kind,oid,size=meta.split()
        path=path.decode("utf8")
        if mode not in (b"100644",b"100755") or kind!=b"blob" or not valid_path(path) or int(size)>MAX_FILE:
            skipped.append(path)
            continue
        total+=int(size)
        if total>MAX_TREE*8:raise ValueError("select a smaller repository")
        entries.append((path,oid,int(size)))
    raw=git("cat-file","--batch",stdin=b"".join(oid+b"\n" for _,oid,_ in entries))
    files={}
    rest=0
    for name,oid,n in entries:
        marker=oid+b" blob "+str(n).encode()+b"\n"
        if not raw.startswith(marker,rest):raise ValueError("invalid tree")
        start=rest+len(marker)
        rest=start+n+1
        try:text=raw[start:start+n].decode("utf8")
        except UnicodeDecodeError:
            skipped.append(name)
            continue
        if "\0" in text:skipped.append(name)
        else:files[name]=text
    if not files:raise ValueError("no readable source files")
    validate_tree(files)
    return revision,files,skipped


def register(name,members,revision,files):
    from backend import projects,task_journal,db
    from backend.core import txt,need
    from backend.models import User,uid
    name=txt(name,"仓库名称",64)
    validate_tree(files)
    with db.Session() as s:
        for key in members:
            user=s.get(User,key)
            need(user and user.enabled,"成员不存在或已停用。")
    folder=projects.catalog_root()
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    ident=uid()
    doc=task_journal.seal(dict(name=name,revision=revision,members=sorted(set(members)),files=files))
    with (folder/(ident+".seed")).open("x",encoding="utf8") as handle:json.dump(doc,handle)
    return ident


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path,nargs="?")
    parser.add_argument("--export",type=Path,help="Write a reviewed text snapshot on the Git host")
    parser.add_argument("--from-export",type=Path,help="Read a reviewed snapshot on the ERP service host")
    parser.add_argument("--name")
    parser.add_argument("--member",action="append")
    parser.add_argument("--commit",default="HEAD")
    parser.add_argument("--register",action="store_true")
    args=parser.parse_args()
    if bool(args.directory)==bool(args.from_export):parser.error("supply one directory or --from-export")
    if args.register and not (args.member and args.name):parser.error("--name and --member are required for registration")
    if args.from_export:
        if args.from_export.stat().st_size>MAX_TREE*6:parser.error("snapshot too large")
        item=json.loads(args.from_export.read_text(encoding="utf8"))
        revision,files,skipped=item["revision"],item["files"],[]
        if not re.fullmatch("[a-f0-9]{40,64}",revision):parser.error("invalid source revision")
        validate_tree(files)
    else:revision,files,skipped=snapshot(args.directory,args.commit)
    if args.export:
        with args.export.open("x",encoding="utf8") as handle:
            json.dump(dict(revision=revision,files=files),handle,ensure_ascii=False)
    print(revision,len(files),"text files",len(skipped),"omitted")
    if args.register:print("registered",register(args.name,args.member,revision,files))
    else:print("\n".join(sorted(files)))


if __name__=="__main__":main()
