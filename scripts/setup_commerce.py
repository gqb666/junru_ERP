"""Register only the path and hash of an administrator-supplied local MCP client."""
import argparse,hashlib,json,sys,shutil,os,re,subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import commerce,config

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--client",required=True,type=Path)
    ap.add_argument("--sha256",required=True)
    ap.add_argument("--use-existing",action="store_true",help="Use this Windows user's existing independent CLI authorization")
    ap.add_argument("--link-known",action="store_true",help="Check seller status. Link only unambiguous merchants for private owner previews")
    ns=ap.parse_args()
    if sys.platform!="win32":raise SystemExit("This setup is for the Windows trial only.")
    client=ns.client.resolve(strict=True)
    if client.name!="accio-standalone.mjs" or client.stat().st_size>1048576 or client.is_relative_to(config.ROOT):
        raise SystemExit("Use the approved standalone client outside the project repository.")
    digest=hashlib.sha256(client.read_bytes()).hexdigest()
    if digest!=ns.sha256.lower():raise SystemExit("File does not match the approved version.")
    node=Path(shutil.which("node.exe") or "").resolve()
    version=subprocess.check_output([str(node),"--version"],text=True,timeout=6,env={"SYSTEMROOT":os.environ["SYSTEMROOT"]},creationflags=subprocess.CREATE_NO_WINDOW)
    if not re.match(r"^v\d+",version) or int(version[1:].split(".")[0])<22:raise SystemExit("Node 22+ is required.")
    local=dict(client=str(client),node=str(node),pin=digest,existing=ns.use_existing)
    path=config.HOME/commerce.RUNTIME
    if path.exists():
        if config.read_secret(path)!=local:raise SystemExit("A different local client is already registered. Review it before replacing.")
    else:config.write_private(path,json.dumps(local).encode())
    if ns.link_known:
        if not ns.use_existing:raise SystemExit("Login from the site first.")
        try:result=commerce.sync(auto=True)
        except Exception:raise SystemExit("Client registered. Check login and sync in the admin page.") from None
        print("Authorized merchant aliases:",len(result["stores"]),"of",len(result["accounts"]))
    print("Local client registration complete.")
if __name__=="__main__":main()
