"""Private, encrypted file shelf. IDs never resolve to a user supplied path."""
import base64
import csv
import io
import json
import re
import threading
import time
from . import upload_validation
from cryptography.fernet import InvalidToken
from . import ai_access,config,excel,extract
from .models import uid,now
from .core import Rule,access,need,txt

LOCK=threading.RLock()
LIMIT=5*1024*1024
FILE_TYPES=("txt","md","json","csv","tsv","xlsx","pdf")
WRITABLE=("txt","md","json","csv","tsv")
GENERATED=("png","py","js","ts","html","css","xml","sql","log","diff","zip")

def scope(u):
    return config.sign("file-scope",config.serialize([u.id,u.role,u.team,u.department_id,access(u),sorted(ai_access.flags(u)-{'developer','shell'})]))

def home(u):
    ai_access.require_flag(u,"files")
    return config.HOME/"artifacts"/config.sign("file-home",u.id)

def filename(value,*,generated=False):
    name=txt(value,"文件名",105)
    need(not re.search(r'[<>:"/\\|?*\x00-\x1f]',name) and not name.startswith(".") and ".." not in name
         and name.rsplit(".",1)[-1].lower() in (FILE_TYPES+GENERATED if generated else FILE_TYPES) and "." in name,"请使用有效的文件名及支持的扩展名")
    return name

def file_id(v):
    need(isinstance(v,str) and re.fullmatch(r"[0-9a-f]{32}",v),"文件编号无效")
    return v

INPUT_TTL=24*60*60


def inputs(u):
    shelf=home(u)
    return shelf.parent/"chat-inputs"/shelf.name


def expire_inputs(folder):
    for p in folder.glob("*.meta"):
        if not re.fullmatch("[a-f0-9]{32}",p.stem):continue
        if time.time()-p.stat().st_mtime>INPUT_TTL:
            p.unlink(missing_ok=True)
            p.with_suffix(".blob").unlink(missing_ok=True)


def save(u,name,data,source="created",chart=None,*,directory=None):
    from . import workspace_files
    name=filename(name,generated=source in ("program","project"))
    temporary=source=="input"
    folder=inputs(u) if temporary else home(u)
    need(0<len(data)<=LIMIT,"文件为空或超过 5 MB")
    item=dict(id=uid(),name=name,kind=name.rsplit(".",1)[1].lower(),size=len(data),created=now(),source=source)
    meta=dict(item,scope=scope(u),actor=u.id,chart=chart)
    with LOCK:
        if temporary:expire_inputs(folder)
        meta["folder"]="" if temporary else workspace_files.current(u,directory)
        meta["version"]=1
        folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        sizes=[p.stat().st_size for p in folder.glob("*.blob")]
        need(len(sizes)<300 and sum(sizes)+len(data)*2<=200*1024*1024,"个人文件空间已满，请在文件页清理")
        blob=folder/(item["id"]+".blob")
        with blob.open("x",encoding="ascii") as f:f.write(config.encrypt(base64.b64encode(data).decode("ascii")))
        try:
            with (folder/(item["id"]+".meta")).open("x",encoding="ascii") as f:f.write(config.encrypt(config.serialize(meta)))
        except Exception:
            blob.unlink(missing_ok=True);raise
    return item

def metadata(folder,key):
    return json.loads(config.decrypt((folder/(file_id(key)+".meta")).read_text(encoding="ascii")))

def listing(u):
    folder=home(u);items=[]
    stamp=scope(u)
    for p in folder.glob("*.meta"):
        try:entry=metadata(folder,p.stem)
        except (OSError,InvalidToken,ValueError,Rule):continue
        if entry.get("source")=="project" and "developer" not in ai_access.flags(u):continue
        if entry.get("scope")!=stamp or u.id!=entry.get("actor"):continue
        row={k:entry[k] for k in ("id","name","kind","size","created","source")}
        items.append(row|dict(folder=entry.get("folder",""),version=entry.get("version",1)))
    return sorted(items,key=lambda x:x["created"],reverse=True)

def read(u,key,meta_only=False):
    folder=home(u)
    try:
        file_id(key)
        if not (folder/(key+".meta")).is_file():
            folder=inputs(u)
            need(time.time()-(folder/(key+".meta")).stat().st_mtime<=INPUT_TTL,"找不到该文件",404,"NOT_FOUND")
        meta=metadata(folder,key)
        need(meta.get("scope")==scope(u) and meta.get("actor")==u.id,"找不到该文件",404,"NOT_FOUND")
        if meta.get('source')=='project':ai_access.require_flag(u,'developer')
        if meta_only:return meta
        return meta,base64.b64decode(config.decrypt((folder/(key+".blob")).read_text(encoding="ascii")))
    except (OSError,InvalidToken,ValueError):raise Rule("找不到该文件",404,"NOT_FOUND") from None

def remove(u,key):
    folder=home(u)
    with LOCK:
        meta=read(u,key,True)
        if meta["source"]=="input":folder=inputs(u)
        for suffix in (".meta",".blob"):(folder/(file_id(key)+suffix)).unlink(missing_ok=True)

def workbook_text(data):
    import openpyxl
    upload_validation.spreadsheet(data,600)
    wb=openpyxl.load_workbook(io.BytesIO(data),read_only=True,data_only=True,keep_links=False)
    try:
        out=io.StringIO()
        for sheet in wb.worksheets:
            if sheet.sheet_state!="visible" or re.search(r"停[)）\]】\s]*$",sheet.title):continue
            out.write("["+sheet.title+"]\n")
            limit=min(sheet.max_column or 64,80)
            for row in sheet.iter_rows(values_only=True,max_col=limit,max_row=min(sheet.max_row or 10000,10000)):
                if any(v!=None for v in row):
                    out.write("\t".join(str(v) if v!=None else "" for v in row).rstrip()+"\n")
                if out.tell()>250000:return out.getvalue()[:250000]+"\n（预览已截断）"
        return out.getvalue()
    finally:wb.close()

def plain(name,data):
    suffix=filename(name).rsplit(".",1)[-1].lower()
    try:
        if suffix=="xlsx":return workbook_text(data)
        if suffix=="pdf":return extract.from_file(name,data)
        return upload_validation.plain(data)
    except Rule:raise
    except Exception:raise Rule("无法读取文件，请核对格式或去除密码") from None

def as_text(u,key,offset=0,length=8000):
    meta,data=read(u,key)
    if meta["kind"] in ("png","zip"):content=""
    elif meta["kind"] in GENERATED:content=upload_validation.plain(data)
    else:content=plain(meta["name"],data)
    return dict(name=meta["name"],text=content[offset:offset+length],offset=offset,total=len(content),
                more=offset+length<len(content))

def write_text(u,name,body):
    suffix=filename(name).rsplit(".",1)[-1].lower()
    need(suffix in WRITABLE,"请使用文本格式，工作簿请用 create_workbook")
    need(isinstance(body,str) and body.strip() and len(body)<=64000 and "\x00" not in body,"文本为空或内容过长")
    if suffix=="json":
        try:json.loads(body)
        except (ValueError,RecursionError):raise Rule("JSON 文件内容格式有误") from None
    if suffix in ("csv","tsv"):
        stream=io.StringIO(newline="")
        delimiter="," if suffix=="csv" else "\t"
        writer=csv.writer(stream,delimiter=delimiter)
        for row in csv.reader(io.StringIO(body),delimiter=delimiter):
            writer.writerow(["'"+cell if cell.lstrip().startswith(("=","+","-","@")) else cell for cell in row])
        body="\ufeff"+stream.getvalue()
    return save(u,name,body.encode("utf8"),"assistant")

def public(item):
    return dict(file_id=item["id"],name=item["name"],size=item["size"],kind=item["kind"])
