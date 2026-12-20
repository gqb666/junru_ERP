"""Issue a short-lived launch handoff to the Netcatty-connected desktop owner.

Run only inside the trial's web container. No web endpoint, credential stdout,
or reusable login secret is created.
"""
import json
import os
import re
import sys
import time
from backend import auth,config

def main():
    if os.getenv("JUNRU_CLOUD_SITE")!="1" or not config.TRIAL:raise SystemExit(2)
    challenge=sys.argv[1] if len(sys.argv)==2 else ""
    if not re.fullmatch("[0-9a-f]{32}",challenge):raise SystemExit(2)
    os.umask(0o077)
    path=config.HOME/("launch-"+challenge)
    for p in config.HOME.glob("launch-*"):
        if re.fullmatch("launch-[0-9a-f]{32}",p.name) and time.time()-p.stat().st_mtime>80:p.unlink(missing_ok=True)
    with path.open("x",encoding="utf8") as out:
        json.dump(dict(ticket=auth.issue_ticket(),proof=config.sign("service",challenge)),out)
    print("JR_LAUNCH_READY")

if __name__=="__main__":main()