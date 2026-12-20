"""Exercise the real vendor entry points with --help in a networkless, credential-free container."""
from pathlib import Path
import ast
import json
import os
import subprocess
import sys
import re

ROOT=Path("/opt/worker")
sys.path.insert(0,str(ROOT))
import merchant

def contract(folder,command):
    """Some commands require store authorization even for --help. Inspect their declared CLI schema directly."""
    for file in folder.glob("scripts/capabilities/*/cmd.py"):
        node=ast.parse(file.read_text(encoding="utf-8-sig"))
        if not any(isinstance(x,ast.Assign) and isinstance(x.value,ast.Constant) and x.value.value==command
                   and any(isinstance(k,ast.Name) and k.id=="COMMAND_NAME" for k in x.targets) for x in node.body):continue
        flags=set()
        for call in ast.walk(node):
            if isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute) and call.func.attr=="add_argument":
                flags.update(v.value for v in call.args if isinstance(v,ast.Constant) and isinstance(v.value,str))
        return flags
    raise ValueError("Missing registered command "+command)

def main():
    if os.environ.get("JUNRU_VALIDATE")!="offline":raise SystemExit("Run from the release validation container")
    seen=set()
    gated=0
    failures=[]
    for name,spec in merchant.SPECS.items():
        args=merchant.argv(dict(action=name,date="2026-11-28",item="1234",days=7,device="ALL",keyword="测试"))
        key=(spec.vendor,args[0],tuple(args[1::2]))
        if key in seen:continue
        seen.add(key)
        cli=ROOT/merchant.folder(name)/"cli.py"
        if not cli.is_file():raise RuntimeError("Missing vendor command "+name)
        if set(args[1::2])-contract(cli.parent,args[0]):raise RuntimeError("Unrecognized CLI arguments for "+name)
        # No store keys or other account state are mounted or sent.
        result=subprocess.run([sys.executable,"-B",str(cli),args[0],"--help"],capture_output=True,
             stdin=subprocess.DEVNULL,cwd="/tmp",timeout=10,env={"HOME":"/tmp","PATH":"/usr/bin:/bin",
             "LANG":"C.UTF-8","PYTHONUTF8":"1","PYTHONPATH":"/opt/worker/packages/vendor",
             "AGENT_WORK_ROOT":"/tmp","OPENCLAW_CONFIG_DIR":"/tmp","PYTHONDONTWRITEBYTECODE":"1"})
        help_text=(result.stdout+result.stderr).decode("utf8","replace")
        absent=[k for k in args[1::2] if k not in help_text]
        try:info=json.loads(result.stdout)
        except ValueError:info={}
        if isinstance(info,dict) and info.get("success") is False and any(reason in info.get("markdown","") for reason in ("AK 未配置","AK 未注入")):
            gated+=1
            continue
        if result.returncode or absent or not help_text.strip():
            error=re.findall(r"(?:ImportError|ModuleNotFoundError): [^\n]{1,80}",help_text)
            print("FAILED",name,result.returncode,absent,error[:1],help_text[:190],flush=True)
            failures.append(name)
    if failures:raise SystemExit(1)
    print("Validated",len(merchant.SPECS),"shop operations using",len(seen),"CLI signatures;",gated,"require a store key before help. No keys or network supplied.")

if __name__=="__main__":main()