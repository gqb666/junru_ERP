"""Install one verified private bundle. Retain previous versions for service rollback."""
from pathlib import Path
import hashlib
import os
import sys
import tempfile
import zipfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from native_manifest import ENTRIES,validated,checked

def install(root):
    version=hashlib.sha256("".join(e[2] for e in ENTRIES.values()).encode()).hexdigest()[:16]
    target=root/"offline"/version
    bundle=root/"run"/"offline.zip"
    if not target.exists():
        target.parent.mkdir(mode=0o700,exist_ok=True,parents=True)
        if bundle.is_symlink() or not bundle.is_file() or bundle.stat().st_size>3000000:
            raise ValueError("Run private package installation before publishing")
        with tempfile.TemporaryDirectory(dir=target.parent) as stage,zipfile.ZipFile(bundle) as data:
            files=data.infolist()
            if sorted(i.filename for i in files)!=sorted(k+".py" for k in ENTRIES):raise ValueError("Unexpected bundle contents")
            for key in ENTRIES:
                name=key+".py"
                if data.getinfo(name).file_size>500000:raise ValueError("Size mismatch")
                raw=data.read(name)
                if not validated(key,raw):raise ValueError("Offline script verification failed")
                path=Path(stage)/name
                path.write_bytes(raw)
                path.chmod(0o400)
            os.rename(stage,target)
        bundle.unlink()
    for key in ENTRIES:checked(target,key)
    return target

if __name__=="__main__":
    os.umask(0o077)
    print("Offline scripts verified:",install(Path.home()/"junru-worker").name)