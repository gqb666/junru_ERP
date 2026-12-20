"""Pack only the reviewed offline entry files for private installation on the operator's server."""
from pathlib import Path
import argparse
import io
import sys
import zipfile

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE))
from cloud.native_manifest import ENTRIES,validated

def entries(home):
    root=(home/"accounts").resolve()
    for key,(name,rel,pin) in ENTRIES.items():
        source=None
        for suffix in ("*/skills/","*/agents/*/agent-core/skills/","*/plugins/installed/*/skills/"):
            for f in root.glob(suffix+name+"/"+rel):
                if f.is_symlink() or not f.resolve().is_relative_to(root) or not f.is_file() or f.stat().st_size>500000:continue
                if any(part.startswith(".gc-") for part in f.parts):continue
                if not (f.parents[len(Path(rel).parts)-1]/"SKILL.md").is_file():continue
                raw=f.read_bytes()
                if validated(key,raw):source=raw;break
            if source is not None:break
        if source is None:raise ValueError("Missing reviewed version of "+name)
        yield key+".py",source

def pack(home,out):
    if out.resolve().is_relative_to(BASE) or out.is_symlink():raise ValueError("Choose a private staging folder outside Git")
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as z:
        for name,raw in entries(home):
            z.writestr(zipfile.ZipInfo(name),raw,compress_type=zipfile.ZIP_DEFLATED)
    with out.open("xb") as f:f.write(buf.getvalue())
    print("Prepared",len(ENTRIES),"verified offline entries, no account data")

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--home",type=Path,default=Path.home()/".accio")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    pack(args.home,args.output)