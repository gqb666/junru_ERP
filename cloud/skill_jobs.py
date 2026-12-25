"""A separate non-networked worker. Only approved, version-pinned CLI entry points are callable."""
from pathlib import Path
import base64
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,"/opt/excel")
import workbook_review
import office_job
from native_manifest import ENTRIES,checked

DIRECTORY=Path("/srv/approved")
SOCKET=Path("/srv/tasks/skills.sock")
RUN="""import runpy,sys
sys.path.insert(0,'/opt/excel')
sys.argv=sys.argv[1:]
runpy.run_path(sys.argv[0],run_name='__main__')
"""
MAX_IN=7*1024*1024
MAX_OUT=1048576

def validate(condition):
    if not condition:raise ValueError("Invalid task")

def dump(path,data):
    path.write_text(json.dumps(data,allow_nan=False,ensure_ascii=False),encoding="utf8")

def command(key,cwd,*args):
    entry=checked(DIRECTORY,key)
    result=subprocess.run([sys.executable,"-IBS","-c",RUN,str(entry),*args],cwd=cwd,
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        env={"LANG":"C.UTF-8","HOME":str(cwd),"TMPDIR":str(cwd)},timeout=14,check=True)
    validate(len(result.stdout)<=2*MAX_OUT)
    return result.stdout

def number(v):
    return type(v) is int and 0<=v<=99999999999999

def label(v):
    validate(isinstance(v,str) and 1<=len(v)<=180 and v.isprintable())
    return "'"+v if v.lstrip().startswith(("=","+","-","@")) else v

def advertising(job,cwd):
    rows=job["rows"]
    validate(isinstance(rows,list) and 0<len(rows)<=500)
    clean=[]
    for item in rows:
        validate(all(number(item[k]) for k in ("spend","clicks","leads")))
        clean.append(dict(name=label(item["tool"]),cost=item["spend"]/100,clicks=item["clicks"],inq=item["leads"]))
    check=job["total"]
    validate(all(number(check[k]) and check[k]==sum(i[k] for i in rows) for k in ("spend","clicks","leads")))
    spec=dict(rows=clean,check=dict(cost=check["spend"]/100,clicks=check["clicks"],inq=check["leads"]),
              title=label(job["title"]),date_label=label(job["date_label"]),out="monitor.xlsx")
    dump(cwd/"input.json",spec)
    command("ad",cwd,"input.json")
    raw=(cwd/"monitor.xlsx").read_bytes()
    validate(raw.startswith(b"PK") and len(raw)<=512000)
    return {"xlsx":base64.b64encode(raw).decode("ascii")}

def date(v):
    return datetime.date.fromisoformat(v).isoformat()

def inquiries(job,cwd):
    day=date(job["date"])
    people=job["people"]
    validate(isinstance(people,list) and 0<len(people)<=1800)
    crm=[];chats=[];ids=set()
    for item in people:
        key=item["id"]
        validate(re.fullmatch("p[0-9]{1,5}",key) and key not in ids)
        ids.add(key)
        if item.get("first"):
            crm.append(dict(buyer_nick=key,gmt_create=date(item["first"]),last_inquiry_time=day))
        if item.get("inquiry") is True:
            chats.append(dict(buyer_loginId=key,dialogue=day+" 00:00:00"))
    dump(cwd/"crm.json",dict(data=dict(items=crm)))
    dump(cwd/"inquiry.json",dict(data=dict(inquiries=chats)))
    output=command("inquiry",cwd,"merge","--date",day,"--crm-file","crm.json","--inquiry-file","inquiry.json")
    answer=json.loads(output)
    grouped={}
    for row in answer["new_customers"]+answer["old_customers"]:
        key=row["buyer_nick"]
        validate(key in ids and key not in grouped)
        value=row["gmt_create_str"]
        if row["sync_type"]=="当日入库":kind="new"
        elif row["sync_type"]=="历史老客户复询":kind="returning"
        elif row["sync_type"].startswith("仅发商品卡片"):kind="unmatched"
        else:kind="late"
        grouped[key]=kind
    validate(ids==set(grouped) and answer["target_date"]==day)
    return dict(groups=grouped)

def check_workbook(job,cwd):
    return workbook_review.review(job,cwd,command)

HANDLERS={"ad":advertising,"inquiry":inquiries,"workbook":check_workbook,"office":office_job.generate}

def handle(raw):
    if not raw or len(raw)>MAX_IN:return dict(ok=False,error="SIZE_LIMIT")
    try:
        job=json.loads(raw)
        key=job["entry"]
        validate(job["action"]=="approved" and key in HANDLERS)
        if key not in ("workbook","office") and len(raw)>196608:return dict(ok=False,error="SIZE_LIMIT")
        with tempfile.TemporaryDirectory(prefix="job-") as tmp:
            data=HANDLERS[key](job,Path(tmp))
        return dict(ok=True,engine="office" if key=="office" else "accio-cli",entry=key,network=False,**data)
    except subprocess.TimeoutExpired:return dict(ok=False,error="TIMEOUT")
    except Exception:return dict(ok=False,error="SKILL_FAILED")

def main():
    os.umask(0o077)
    for key in ENTRIES:checked(DIRECTORY,key)
    SOCKET.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
        listener.bind(str(SOCKET))
        listener.listen(5)
        while True:
            conn,_=listener.accept()
            with conn:
                try:
                    conn.settimeout(32)
                    result=handle(conn.makefile("rb").read(MAX_IN+1))
                    data=json.dumps(result,ensure_ascii=False,allow_nan=False).encode("utf8")
                    limit=MAX_IN if result.get("entry")=="office" else MAX_OUT
                    conn.sendall(data if len(data)<=limit else b'{"ok":false,"error":"OUTPUT_LIMIT"}')
                except (OSError,ValueError):pass

if __name__=="__main__":main()
