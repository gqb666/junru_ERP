"""Bootstrap the loopback release from a short-lived GitHub source archive URL.

The local publisher passes only a short-lived download ticket to the private
run directory. The GitHub API credential never crosses that boundary.
"""
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile
import tempfile
from urllib.parse import urlsplit
import urllib.request
import shutil

def fetch(home,commit,expected):
    if not re.fullmatch("[a-f0-9]{40}",commit) or not re.fullmatch("[a-f0-9]{64}",expected):raise ValueError("invalid revision")
    os.umask(0o077)
    ticket=home/"run"/"release.ticket"
    address=ticket.read_text(encoding="utf8").strip()
    ticket.unlink()
    endpoint=urlsplit(address)
    if not (endpoint.scheme=="https" and endpoint.netloc=="codeload.github.com" and
            endpoint.path.lower().startswith("/gqb666/junru_erp/") and endpoint.path.endswith(commit)):
        raise ValueError("unexpected archive target")
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**k):return None
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    releases=home/"site"/"releases";releases.mkdir(parents=True,exist_ok=True)
    target=releases/commit
    with tempfile.TemporaryDirectory(dir=releases) as temp:
        staging=Path(temp)/"src"
        from http.client import IncompleteRead
        for attempt in range(3):
            try:
                with opener.open(address,timeout=28) as data:
                    buf=data.read(25*1024*1024+1)
                    if len(buf)>25*1024*1024:raise ValueError("archive too large")
                    (Path(temp)/"code.tgz").write_bytes(buf)
                break
            except (IncompleteRead,OSError):
                if attempt==2:raise
        digests={}
        with tarfile.open(Path(temp)/"code.tgz","r:gz") as tar:
            size=0
            for item in tar:
                if item.isdir():continue
                path=PurePosixPath(item.name)
                size+=item.size
                if not item.isfile() or path.is_absolute() or ".." in path.parts or len(path.parts)<2 or size>65*1024*1024:
                    raise ValueError("invalid archive member")
                name="/".join(path.parts[1:])
                dest=staging/name
                dest.parent.mkdir(exist_ok=True,parents=True)
                content=tar.extractfile(item).read()
                with dest.open("xb") as out:out.write(content)
                digests[name]=hashlib.sha256(content).hexdigest()
        manifest="".join(n+"\0"+digests[n]+"\n" for n in sorted(digests))
        if hashlib.sha256(manifest.encode()).hexdigest()!=expected:
            print("File count",len(digests))
            raise ValueError("revision does not match local git")
        if not target.exists():staging.rename(target)
        print("VERIFIED",commit[:10],len(digests))

if __name__=="__main__":
    try:fetch(Path.home()/"junru-worker",sys.argv[1],sys.argv[2])
    except Exception as e:
        import traceback
        print("Download failed",type(e).__name__,getattr(e,"code",""),[f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename.endswith("pull.py")])
        raise SystemExit(1)