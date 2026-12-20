"""Pin the vendor commands installed on the Linux worker. Ignore bundled data and logs."""
from hashlib import sha256
import http.client
import io
import os
from pathlib import Path
import sys
import tempfile
import urllib.request
import zipfile
import time

MANIFEST={
    "1688-shop-health-check":{
        "rev":"b8656dfbb6d957c822be6a0a6c21398f860b9e30",
        "sha":"b34493c3825e70d1de8b6566e6a31c7b4562a592e3d8952748bfece9aa344fa9"
    },
    "1688-shop-crm-customer-filter":{
        "rev":"2b73e71de4e77fd18014a9d95ae6f20b0e0e7cd8",
        "sha":"ac968979dab4fe76898431fd66cc300986385a9dad5f225f996da8e5637ffffc"
    },
    "1688-shop-daily-report": {
        "rev": "195fde7da32b1d3fdda36c60baf6c86b0f2b1a03",
        "sha": "9dd055e6b4d137f84b877c28a7b88ac1dbc4e89ef9e0921549c16ee050a821e0"
    },
    "1688-product-analysis": {
        "rev": "461f8c4d486cf192cc4490cbf1daf6a572f7918e",
        "sha": "e13b6ae0e164295286a552269c66cc0daef1a9404f8e2f514589ff1e9809dd85"
    },
    "1688-item-title-optimizer": {
        "rev": "1c874abb85b83a30f1e5e4b0e27165ea9b077b1a",
        "sha": "6a63ed4200cf6b1cdb603adf47439be60d09637e59d8eaef4e10c5a136c98152"
    },
    "1688-marketing": {
        "rev": "0e31ca17402d23170f0083817ff1ae5378e4b4f5",
        "sha": "4b75e2a75245b456e6e4bfdb2d0de6bfd879f33b29ade59559fb7e8e00753aa1"
    }
}

def verify(name,info):
    target=Path.home()/"junru-worker"/"extras"/(name+"-"+info["rev"])
    target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if target.exists():
        result=sha256()
        for p in sorted(target.rglob("*.py"),key=lambda x:x.as_posix()):
            result.update(p.relative_to(target).as_posix().encode()+b"\0"+p.read_bytes())
        if result.hexdigest()!=info["sha"]:raise ValueError("unexpected existing release")
        return
    url="https://codeload.github.com/next-1688/"+name+"/zip/"+info["rev"]
    with urllib.request.urlopen(url,timeout=35) as stream:
        content=stream.read(4000000)
    z=zipfile.ZipFile(io.BytesIO(content));digest=sha256()
    if z.comment.decode("ascii")!=info["rev"]:raise ValueError("wrong commit")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder=Path(tmp)/"files"
        for path in sorted(p for p in z.namelist() if p.endswith(".py")):
            label=path.split("/",1)[1]
            if ".." in Path(label).parts or label.startswith("/") or z.getinfo(path).file_size>1000000:raise ValueError("invalid path")
            data=z.read(path)
            digest.update(label.encode()+b"\0"+data)
            dest=folder/label
            dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open("xb") as f:f.write(data)
        if digest.hexdigest()!=info["sha"]:raise ValueError("CLI manifest mismatch")
        folder.rename(target)

if __name__=="__main__":
    if sys.platform!="linux":raise SystemExit("Use the Linux worker")
    os.umask(0o077)
    for name,info in MANIFEST.items():
        for attempt in range(3):
            try:
                verify(name,info)
                print("Validated",name,info["rev"][:10],flush=True)
                break
            except (OSError,http.client.IncompleteRead,zipfile.BadZipFile):
                if attempt==2:raise
                time.sleep(2)