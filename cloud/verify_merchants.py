"""Exercise the real vendor entry points with --help in a networkless, credential-free container."""
from pathlib import Path
import os
import subprocess
import sys
import re

ROOT=Path("/opt/worker")
sys.path.insert(0,str(ROOT))
import merchant

def main():
    if os.environ.get("JUNRU_VALIDATE")!="offline":raise SystemExit("Run from the release validation container")
    seen=set()
    for name,spec in merchant.SPECS.items():
        args=merchant.argv(dict(action=name,date="2026-11-28",item="1234",days=7,device="ALL",keyword="测试"))
        key=(spec.vendor,args[0],tuple(args[1::2]))
        if key in seen:continue
        seen.add(key)
        cli=ROOT/merchant.folder(name)/"cli.py"
        if not cli.is_file():raise RuntimeError("Missing vendor command "+name)
        # No store keys or other account state are mounted or sent.
        result=subprocess.run([sys.executable,"-B",str(cli),args[0],"--help"],capture_output=True,
             stdin=subprocess.DEVNULL,cwd="/tmp",timeout=10,env={"HOME":"/tmp","PATH":"/usr/bin:/bin",
             "LANG":"C.UTF-8","PYTHONUTF8":"1","PYTHONPATH":"/opt/worker/packages/vendor",
             "AGENT_WORK_ROOT":"/tmp","OPENCLAW_CONFIG_DIR":"/tmp","PYTHONDONTWRITEBYTECODE":"1"})
        help_text=(result.stdout+result.stderr).decode("utf8","replace")
        absent=[k for k in args[1::2] if k not in help_text]
        if result.returncode or absent or not help_text.strip():
            error=re.findall(r"(?:ImportError|ModuleNotFoundError): [^\n]{1,80}",help_text)
            print("FAILED",name,result.returncode,absent,error[:1],flush=True)
            raise SystemExit(1)
    print("Validated",len(merchant.SPECS),"shop operations using",len(seen),"CLI signatures, no keys and no network.")

if __name__=="__main__":main()