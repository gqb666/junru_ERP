"""Launch only the fixed arithmetic project used by local acceptance tests."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zlib
from cloud import developer_job

BAD="def add(a, b):\n    return a - b\n"
GOOD=BAD.replace("a - b","a + b")
TEST="""import unittest
from totals import add

class Sums(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(20, 22), 42)
"""
NODE="""const {test}=require('node:test')
const assert=require('node:assert/strict')
test('sum',()=>assert.equal(20+22,42))
"""
FILES={"totals.py":BAD,"test_totals.py":TEST}
REPORT="""import json,sys
data=json.load(sys.stdin)
for row in data:
    if row.get("tool")=="cash_summary":
        print("received",row["data"]["net_received"])
    elif row.get("tool","").startswith("shop_"):
        print("shop result",row["tool"])
    elif "rows" in row:
        print("table",len(row["rows"]))
"""
ANALYZE="""import json, sys
from decimal import Decimal

data = json.load(sys.stdin)[0]["data"]
cost = data["columns"].index("消耗")
inquiries = data["columns"].index("询盘")
spend = sum(Decimal(str(r[cost])) for r in data["rows"])
count = sum(int(r[inquiries]) for r in data["rows"])
cpl = float(round(spend / count, 2)) if count else None
print(json.dumps({
    "title": "三店投放",
    "columns": ["总消耗", "询盘", "询盘成本"],
    "rows": [[float(spend), count, cpl]],
    "formats": ["¥", "#", "¥"]
}))
"""
EXPECTED={**FILES,"sum.test.js":NODE,"report.py":REPORT,"ads.py":ANALYZE}
METHOD="python -m unittest -v"


def fixed_job(job):
    if job.get("action")!="project":raise ValueError("unsupported fixture")
    payload=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
    for tree in (payload.get("base",{}),payload["files"]):
        if any(k not in EXPECTED or not (v==EXPECTED[k] or k=="totals.py" and v==GOOD)
               for k,v in tree.items()):raise ValueError("only arithmetic fixture files are executable")
    with tempfile.TemporaryDirectory() as temp:
        def launch(argv,root):
            if argv[0] in ("/bin/sh","sh"):
                exe=shutil.which("sh") or shutil.which("bash")
                if not exe:raise RuntimeError("shell unavailable")
                command=["-c",argv[2]]
            else:
                exe=sys.executable if argv[0]=="python" else shutil.which(argv[0])
                command=argv[1:]
            env={k:v for k,v in os.environ.items() if k.upper() in ("PATH","SYSTEMROOT","PATHEXT","TEMP","TMP","WINDIR")}
            env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT="0",
                       PYTHONUTF8="1",PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",PYTHONDONTWRITEBYTECODE="1")
            stdin=json.dumps(payload["input"],ensure_ascii=False).encode() if "input" in payload else None
            proc=subprocess.run([exe,*command],env=env,cwd=root,input=stdin,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=15)
            return proc.returncode,proc.stdout.decode("utf8","replace")
        result=developer_job.execute(payload,Path(temp),launch)
        return dict(ok=True,engine="fixture",network=False,**result)
