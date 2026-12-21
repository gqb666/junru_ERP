"""Link the Windows desktop app to the cloud worker via the operator's Netcatty."""
import argparse,asyncio,getpass,json,re,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import cloud,config

def main():
    if sys.platform!="win32":raise SystemExit("Windows desktop only")
    ap=argparse.ArgumentParser()
    ap.add_argument("--host-id",required=True)
    ap.add_argument("--directory",required=True)
    ap.add_argument("--port",type=int,default=47391)
    args=ap.parse_args()
    if not re.fullmatch(r"[a-f0-9-]{36}",args.host_id) or not 1<=args.port<=65535:raise SystemExit("Invalid Netcatty endpoint")
    target=config.HOME/cloud.PROFILE
    if target.exists():raise SystemExit("Already linked. Rename the existing protected profile before relinking.")
    profile=dict(host_id=args.host_id,directory=args.directory,port=args.port,bearer=getpass.getpass("Netcatty connection: "))
    try:
        state=asyncio.run(cloud.exchange(b'{"action":"health"}',profile))
        if not state.get("ok") or not (state.get("compute") or state.get("version")==1 and state.get("image")):raise ValueError()
    except Exception as exc:
        while hasattr(exc,"exceptions"):exc=exc.exceptions[0]
        raise SystemExit("Worker not ready: "+type(exc).__name__)
    config.write_private(target,config.serialize(profile).encode())
    print("Verified Netcatty worker and saved the current Windows account's encrypted profile.")
if __name__=="__main__":main()