"""Render and validate script deliverables, separated from the untrusted runner."""
import base64
import csv
import io
import json
import re
import struct
import zlib

from . import ai_access, artifacts, cloud, config, db, excel, upload_validation
from .core import need,Rule

RUNTIME=(config.ROOT/"cloud"/"program_io.py").read_text(encoding="utf8")
OUTPUTS={"txt","md","json","csv","tsv","png","xlsx","py","js","ts","html","css","xml","sql","log","diff"}
GUIDE="""脚本可以直接交付多个文件。用 emit_file('名称.txt',文本或字节) 生成文本、Markdown、JSON、CSV、Python 源码等。要图片使用 emit_png('图.png',宽,高,像素字节) 或 emit_file 输出有效 PNG 字节。需要第三方依赖、完整磁盘工作区或生成 PPT/Word/PDF 时，直接使用 project_shell 在共享 Linux 虚拟机中安装依赖并运行脚本。用 emit_workbook('报告.xlsx',表列表)，每张表含 title、columns、rows，可含 formats（s、#、¥、%）。附件按传入的文档编号顺序出现在 documents，元素含 name 与 content 字节。"""


def png(raw):
    """Verify chunk bounds, CRCs, dimensions and the decompressed scanlines."""
    def valid(ok):
        need(ok,"PNG 图片不完整或无法解码，请按 RGB 或 RGBA 逐行生成。",422,"TASK_INPUT")
    valid(raw.startswith(b"\x89PNG\r\n\x1a\n"))
    i=8
    header=None
    blocks=[]
    while i+12<=len(raw):
        n,kind=struct.unpack_from(">I4s",raw,i)
        end=i+n+12
        valid(end<=len(raw) and zlib.crc32(raw[i+4:end-4])==struct.unpack_from(">I",raw,end-4)[0])
        buf=raw[i+8:end-4]
        if kind==b"IHDR":
            valid(i==8 and n==13)
            width,height,depth,color,compress,filtering,interlace=struct.unpack(">IIBBBBB",buf)
            valid(depth==8 and color in (2,6) and not (compress or filtering or interlace)
                  and 0<width<=4096 and 0<height<=4096)
            header=(width,height)
            stride=width*(3 if color==2 else 4)+1
        elif kind==b"IDAT":
            valid(header)
            blocks.append(buf)
        elif kind==b"IEND":
            valid(header and blocks and n==0 and end==len(raw))
            d=zlib.decompressobj()
            try:unpacked=d.decompress(b"".join(blocks),stride*height+1)
            except zlib.error:raise Rule("图片压缩数据有误，请修正后再生成。",422,"TASK_INPUT") from None
            valid(d.eof and not d.unused_data and len(unpacked)==stride*height and
                  all(unpacked[k]<=4 for k in range(0,len(unpacked),stride)))
            return header
        else:valid(header and kind[0]&32)
        i=end
    valid(False)


def tabular_csv(content,delimiter):
    # A CSV downloaded from an untrusted program must not execute formulas.
    target=io.StringIO(newline="")
    writer=csv.writer(target,delimiter=delimiter)
    for row in csv.reader(io.StringIO(content,newline=""),delimiter=delimiter):
        writer.writerow(["'"+v if v.lstrip().startswith(("=","+","@","-")) and
                         not re.fullmatch(r"[-+]?\d+(?:\.\d+)?",v.strip()) else v for v in row])
    return ("\ufeff"+target.getvalue()).encode("utf8")


def decode(item,turn,args):
    from .shop_batch import parse_tables, sheet
    name=artifacts.filename(item.get("name"),generated=True)
    kind=name.rsplit(".",1)[-1].lower()
    need(kind in OUTPUTS,"此文件类型不支持，请改用文本、PNG、CSV 或工作簿。",422,"TASK_INPUT")
    if kind=="xlsx":
        tables=parse_tables(item.get("sheets"))
        focus=choose_table(turn,tables,args)
        raw=excel.workbook([sheet(t) for t in tables],"脚本生成",trial=False,focus=focus)
    else:
        raw=base64.b64decode(item.get("body",""),validate=True)
        if kind=="png":png(raw)
        else:
            text=upload_validation.plain(raw)
            if kind=="json":json.loads(text)
            if kind in ("tsv","csv"):raw=tabular_csv(text,"\t" if kind=="tsv" else ",")
    need(0<len(raw)<=artifacts.LIMIT,"输出文件为空或超出个人文件限制。",422,"TASK_INPUT")
    return name,raw,tables if kind=="xlsx" else []


def docs(turn,args):
    result=[]
    indexes=args.get("attachments",[])
    if not indexes:return result
    with db.Session() as s:
        u=turn.verify(s)
        need("read_file" in turn.allowed and ai_access.permitted(u,"read_file"),"文档读取权限已变化。",403)
        for idx in indexes:
            need(1<=idx<=len(turn.documents),"请按本轮已选文档的编号读取。",422,"TASK_INPUT")
            meta,body=artifacts.read(u,turn.documents[idx-1])
            result.append(dict(name=meta["name"],body=base64.b64encode(body).decode("ascii")))
    return result


def choose_table(turn,tables,args):
    from . import shop_batch
    focus=shop_batch.primary(tables,args,0)
    if turn.batch and turn.batch.audit:
        verified=turn.batch.audit.check(tables)
        if verified is not None:return verified
    return focus


def execute(turn,args,data):
    payload=dict(source=args["code"],input=data,documents=docs(turn,args))
    from . import execution_profile
    if execution_profile.vm_only():
        from . import project_shell
        result=project_shell.require_inline_success(project_shell.run_inline(turn,RUNTIME,payload))
    else:
        result=cloud.request(dict(action="python",entry="program",code=RUNTIME,data=payload))
    try:
        response=json.loads(result["stdout"])
        need(type(response) is dict and type(response.get("text")) is str and isinstance(response.get("outputs"),list)
             and all(isinstance(t,dict) for t in response["outputs"]),"脚本输出结构有误。",422,"TASK_INPUT")
        from .shop_batch import parse_tables
        files=[decode(item,turn,args) for item in response["outputs"]]
        tables=next((sheets for _,_,sheets in files if sheets),None)
        if not tables and response.get("tables"):tables=parse_tables(response["tables"])
        focus=choose_table(turn,tables,args) if tables else 0
        need(len({name.casefold() for name,_,_ in files})==len(files),"本次输出有重名文件。",422,"TASK_INPUT")
    except Rule as exc:
        if exc.status==422:raise Rule(exc.message,422,"TASK_INPUT") from None
        raise
    except (ValueError,TypeError,csv.Error,RecursionError,OverflowError):
        raise Rule("文件数据无法解析，请按输出格式修复脚本。",422,"TASK_INPUT") from None
    records=[]
    with db.Session() as s:
        u=turn.verify(s)
        need(ai_access.permitted(u,"run_python"),"计算权限已变化。",403)
        if files:
            # In the shared-VM profile native office tools are intentionally
            # removed from the model catalog. Script-authored artifacts still
            # need the member's personal-files grant, though. Gating on the
            # removed create_workbook tool made every valid PNG/CSV/XLSX script
            # look like an unknown side effect.
            need(ai_access.permitted(u,"create_workbook"),
                 "当前任务没有个人文件权限。",403)
            with artifacts.LOCK:
                try:
                    for name,raw,_ in files:records.append(artifacts.save(u,name,raw,"program"))
                except Exception:
                    for item in records:artifacts.remove(u,item["id"])
                    raise
    if tables:stage_tables(turn,tables,focus,any(r["kind"]=="xlsx" for r in records))
    return response["text"],records


def stage_tables(turn,tables,focus,exported=False):
    """Use one verified set of tables across project commands and one-off scripts."""
    turn.task.tables=tables
    turn.task.focus=focus
    if turn.batch:
        turn.batch.script=turn.batch.calculated=True
        if not turn.batch.exported or exported:
            turn.batch.tables=tables
            turn.batch.focus=focus
        if exported:turn.batch.exported=True
