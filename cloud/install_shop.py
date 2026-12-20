"""Install only the reviewed Python files of next-1688/1688-shop-operate on Linux."""
from pathlib import Path, PurePosixPath
import hashlib
import os
import sys
import zipfile

REV="77b2adddaa33c3c8b77f48962c9e1256f468228b"
SHA="af7f51f1355592f751eb3a84fa094194a01cd86ecaf8c2c031d223a3069a2ddd"
ROOT=Path(__file__).resolve().parent

def install():
    if sys.platform!="linux":raise SystemExit("Only run this installer on the Linux worker")
    os.umask(0o077)
    target=ROOT/("shop-"+REV)
    with zipfile.ZipFile(ROOT/"packages"/"shop-source.zip") as z:
        code={}
        h=hashlib.sha256()
        for name in sorted(n for n in z.namelist() if n.endswith(".py")):
            path=name.split("/",1)[1]
            if PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts or z.getinfo(name).file_size>1024*1024:
                raise ValueError("Unexpected package member")
            code[path]=z.read(name)
            h.update(path.encode()+b"\0"+code[path])
        if z.comment.decode()!=REV or h.hexdigest()!=SHA:raise ValueError("Unexpected skill revision")
        if target.exists():
            if any((target/p).read_bytes()!=d for p,d in code.items()):raise ValueError("Skill differs from approved release")
        else:
            target.mkdir()
            for name,data in code.items():
                dest=target/name
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(data)
        print("Shop CLI",REV[:10],"verified",len(code),"Python files")
if __name__=="__main__":install()