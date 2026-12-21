"""Run reviewed Accio offline tasks in the company worker using only authorized projections."""
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile,ZIP_DEFLATED
from xml.etree import ElementTree as XML
import base64
import json
import re
from sqlalchemy import select
from . import ai_access,artifacts,cloud,excel,operations,permissions,shops
from .models import Inquiry
from .core import need,Rule,datestr,period,money,txt,visible_inquiry

BAD="云端技能返回的结果未通过校验"
TOKENS={"new":"当日新增","returning":"历史客户复询","late":"延后入库，待核对","unmatched":"缺少首条记录，待核对"}

def request(entry,**values):
    result=cloud.request(dict(action="approved",entry=entry,**values))
    need(result.get("engine")=="accio-cli" and result.get("entry")==entry and result.get("network") is False,BAD,503,"JOB_FAILED")
    return result

def trial(u):
    return bool(permissions.workspace(u).options.get("trial",True))

def saved(u,name,blob,summary):
    file=artifacts.public(artifacts.save(u,name+".xlsx",blob,"accio"))
    return file|dict(summary=summary,engine="accio-cli")

def validate_ad(blob,rows,title):
    """Allow only the exact computed columns and subtotal cells of the reviewed writer."""
    import openpyxl
    with ZipFile(BytesIO(blob)) as z:
        need(len(z.namelist())<30 and sum(i.file_size for i in z.infolist())<=4000000 and
             not any(i.lower().endswith(".bin") or "external" in i.lower() or
                     i.endswith(".rels") and b'TargetMode="External"' in z.read(i) for i in z.namelist()),BAD)
    wb=openpyxl.load_workbook(BytesIO(blob),keep_links=False)
    try:
        sheet=wb.active
        last=len(rows)+3
        need(len(wb.sheetnames)==1 and sheet.max_row==last and sheet.max_column==8 and sheet["A1"].value==title,BAD)
        expected={f"{col}{last}":f"=SUM({col}3:{col}{last-1})" for col in "CDF"}
        for r in range(3,last+1):
            for col,a,b in (("E","C","D"),("G","F","D"),("H","C","F")):
                expected[f"{col}{r}"]=f'=IFERROR({a}{r}/{b}{r},"")'
        actual={c.coordinate:c.value for row in sheet for c in row if c.data_type=="f"}
        need(expected==actual,BAD)
        for r,item in enumerate(rows,3):
            name=item["tool"]
            if name.lstrip().startswith(("=","+","-","@")):name="'"+name
            need(sheet[f"B{r}"].value==name and Decimal(str(sheet[f"C{r}"].value))*100==item["spend"]
                 and sheet[f"D{r}"].value==item["clicks"] and sheet[f"F{r}"].value==item["leads"],BAD)
    finally:wb.close()

def cache_ad(blob,rows,total):
    """Retain original formulas and add computed values for previews without a calculation engine."""
    values={}
    for r,item in enumerate([*rows,total],3):
        spend=Decimal(item["spend"])/100
        clicks,leads=item["clicks"],item["leads"]
        if clicks:
            values[f"E{r}"]=spend/clicks
            values[f"G{r}"]=Decimal(leads)/clicks
        if leads:values[f"H{r}"]=spend/leads
    subtotal=len(rows)+3
    values.update({f"C{subtotal}":Decimal(total["spend"])/100,f"D{subtotal}":total["clicks"],f"F{subtotal}":total["leads"]})
    out=BytesIO()
    ns="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with ZipFile(BytesIO(blob)) as src,ZipFile(out,"w",compression=ZIP_DEFLATED) as dst:
        for path in src.namelist():
            xml=src.read(path)
            if path=="xl/worksheets/sheet1.xml":
                tree=XML.fromstring(xml)
                for cell in tree.iter(ns+"c"):
                    addr=cell.get("r")
                    if addr in values:
                        need(cell.find(ns+"f") is not None,BAD)
                        val=cell.find(ns+"v")
                        if val is None:val=XML.SubElement(cell,ns+"v")
                        val.text=str(values.pop(addr))
                xml=XML.tostring(tree,encoding="utf-8",xml_declaration=True)
            dst.writestr(path,xml)
    need(not values,BAD)
    return out.getvalue()

def advertising(s,u,args):
    month=period(args["month"])
    store=operations.store_name(args["store"]) if args.get("store") else ""
    records=operations.entries(s,u,month,month)
    ads=operations.advertising(records,month,store)
    rows=[{k:r[k] for k in ("tool","spend","clicks","leads")} for r in ads["tools"]]
    need(rows,"所选月份和店铺还没有可见的投放记录，请先登记或导入广告数据")
    need(len(rows)<=500,"投放工具超过 500 个，请按店铺分别制作")
    total={k:ads["totals"][k] for k in ("spend","clicks","leads")}
    title="广告投放监测 · "+(store or "可见店铺合计")+" · "+month+(" · 模拟数据" if trial(u) else "")
    need(all(row["tool"].isprintable() for row in rows),"请先去除投放工具名称中的换行符")
    result=request("ad",title=title,date_label=month,rows=rows,total=total)
    try:
        blob=base64.b64decode(result["xlsx"],validate=True)
        validate_ad(blob,rows,title)
        blob=cache_ad(blob,rows,total)
    except Exception:raise Rule(BAD,503,"JOB_FAILED") from None
    note=f'{month} 共 {len(rows)} 个投放工具，消耗 {money(total["spend"])} 元，点击 {total["clicks"]} 次，广告询盘 {total["leads"]} 条。'
    return saved(u,"广告监测_"+(store or "可见店铺")+"_"+month,blob,note)

def ledger(s,u,day,store):
    from .store_sources import variants
    if store:need(store in shops.variants("1688"),"请选择 1688 店铺")
    query=select(Inquiry).where(Inquiry.date==day,Inquiry.platform.in_(variants(store) if store else shops.variants("1688")))
    today=[i for i in s.scalars(query.order_by(Inquiry.created_at,Inquiry.id)) if visible_inquiry(u,i)]
    need(today,"当日没有可见的 1688 询盘")
    ids={i.first_id for i in today if i.status=="重复" and i.first_id}
    visible={}
    if ids:
        for i in s.scalars(select(Inquiry).where(Inquiry.id.in_(ids),Inquiry.status=="有效",Inquiry.date<=day)):
            if visible_inquiry(u,i):visible[i.id]=i.date
    counts=Counter(i.status for i in today)
    people={}
    for row in today:
        if row.status not in ("有效","重复"):continue
        # A confirmed first inquiry is the authority. Never infer someone's identity from a name.
        key=row.first_id if row.status=="重复" and row.first_id else row.id
        first=day if row.status=="有效" else visible.get(key)
        person=people.setdefault(key,dict(label=row.account or "未填账号",first=first,inquiry=True,events=0,valid=0))
        person["events"]+=1
        person["valid"]+=int(row.status=="有效")
    note=f'可见询盘 {len(today)} 条，有效 {counts["有效"]} 条，重复 {counts["重复"]} 条，待核 {counts["待核"]} 条，无效 {counts["无效"]} 条。'
    need(people,note+" 当日没有可供复核的有效或重复询盘。")
    return list(people.values()),note

def day_of(raw):
    if type(raw) in (int,float):
        try:return datestr(datetime.fromtimestamp(raw/1000,timezone(timedelta(hours=8))).date().isoformat())
        except (ValueError,OSError,OverflowError):raise Rule("请核对建档时间戳，使用毫秒格式") from None
    need(isinstance(raw,str),"请填写日期或毫秒时间戳")
    return datestr(raw.strip()[:10])

def from_file(u,args,day):
    def read(file_id):
        item,blob=artifacts.read(u,file_id)
        need(item["kind"]=="json","请选择 1688 导出的 JSON 文件")
        try:
            value=json.loads(artifacts.plain(item["name"],blob))
            need(isinstance(value,dict),"请核对导出文件格式")
            return value
        except (ValueError,RecursionError):raise Rule("请检查文件能否正常打开") from None
    source=read(args["file_id"])
    if args.get("inquiry_file_id"):
        crm=source;chats=read(args["inquiry_file_id"])
    else:
        crm=source.get("crm");chats=source.get("inquiries")
    def rows(payload,key):
        if isinstance(payload,dict):payload=payload.get("data",payload)
        if isinstance(payload,dict):payload=payload.get(key)
        need(isinstance(payload,list) and all(isinstance(x,dict) for x in payload),"请提供 CRM 客户清单和询盘记录两组数据")
        return payload
    people={}
    def get(buyer):
        label=txt(buyer,"平台账号",128)
        return people.setdefault(label,dict(label=label,first=None,inquiry=False,events=0,valid=None))
    for row in rows(crm,"items"):
        if day_of(row.get("last_inquiry_time"))!=day:continue
        person=get(row.get("buyer_nick"))
        if row.get("gmt_create") is not None:
            when=day_of(row["gmt_create"])
            person["first"]=min(when,person["first"] or when)
        person["inquiry"]=True
    for row in rows(chats,"inquiries"):
        stamp=row.get("last_inquiry_time") or row.get("date")
        if not stamp:
            dialogue=row.get("dialogue","")
            need(isinstance(dialogue,str) and re.match(r"^\d{4}-\d{2}-\d{2}",dialogue),"询盘缺少日期，请填 date 或带日期的对话记录")
            stamp=dialogue
        if day_of(stamp)!=day:continue
        person=get(row.get("buyer_loginId"))
        person["inquiry"]=True;person["events"]+=1
    need(people,"两份文件中没有该日期的询盘")
    return list(people.values()),"仅核对上传的 CRM 与询盘导出，未写入运营询盘。"

def inquiries(s,u,args,files=False):
    day=datestr(args["date"])
    people,note=from_file(u,args,day) if files else ledger(s,u,day,args.get("store",""))
    need(len(people)<=1800,"客户数超过 1800，请分店铺或分批核对")
    group={f"p{n}":item for n,item in enumerate(people,1)}
    data=[dict(id=k,first=v["first"],inquiry=v["inquiry"]) for k,v in group.items()]
    result=request("inquiry",date=day,people=data)
    mapping=result.get("groups")
    need(isinstance(mapping,dict) and mapping.keys()==group.keys() and all(x in TOKENS for x in mapping.values()),BAD,503,"JOB_FAILED")
    rows=[]
    for key,item in group.items():
        kind=mapping[key]
        first=item["first"]
        expected="unmatched" if not first else "late" if first>day else "returning" if first<day else "new"
        need(kind==expected,BAD,503,"JOB_FAILED")
        label="未建档，待核对" if files and kind=="unmatched" else TOKENS[kind]
        if not files and kind=="new":
            if not item["valid"]:label="当日已有首询，本次重复"
            elif item["events"]>1:label=f'当日新增，另有 {item["events"]-1} 条重复'
        rows.append([item["label"],first or "—",item["events"],label])
    if files:
        counts=Counter(mapping.values())
        note+=f'当日建档 {counts["new"]} 人，历史复询 {counts["returning"]} 人，延迟入库 {counts["late"]} 人，缺少建档 {counts["unmatched"]} 人。后两项待核对。'
    else:
        counts=Counter(mapping.values())
        note+=f'其中历史客户复询 {counts["returning"]} 人，首询不可见 {counts["unmatched"]} 人。'
    title="1688 双源核对" if files else "1688 询盘台账核对"
    detail=excel.custom(["平台账号","首次建档" if files else "首询日期","对话记录数" if files else "当日可见记录数","核对结果"],rows,"客户明细")
    info=excel.custom(["日期","范围","说明"],[[day,"上传的两份数据" if files else args.get("store","可见 1688 询盘"),note]],title)
    blob=excel.workbook([info,detail],day[:7],trial(u))
    return saved(u,title+"_"+day,blob,note)

def workbook(u,args):
    meta,blob=artifacts.read(u,args["file_id"])
    need(meta["kind"]=="xlsx","请选择一份 .xlsx 工作簿")
    report=request("workbook",xlsx=base64.b64encode(blob).decode("ascii")).get("review")
    need(isinstance(report,dict) and all(type(report.get(k)) is int and 0<=report[k]<=10000000 for k in
        ("errors","warnings","infos","sheets","skipped","formulas")),BAD,503,"JOB_FAILED")
    rows=report.get("issues")
    labels={"error":"错误","warning":"提醒","info":"建议"}
    need(isinstance(rows,list) and len(rows)<=800 and all(isinstance(row,list) and len(row)==5 and
        all(isinstance(v,str) and len(v)<=320 for v in row) and row[0] in labels for row in rows),BAD,503,"JOB_FAILED")
    totals=report["errors"]+report["warnings"]+report["infos"]
    need(totals>=len(rows) and bool(report.get("truncated"))==(totals>len(rows)),BAD,503,"JOB_FAILED")
    summary=(f'已检查 {report["sheets"]} 张表、{report["formulas"]} 个公式，跳过 {report["skipped"]} 张停用或隐藏表。'
             f'{report["errors"]} 项错误，{report["warnings"]} 项提醒，{report["infos"]} 项建议。')
    if report["truncated"]:summary+=f'明细列出 {len(rows)} 项。'
    checks=excel.custom(["源文件","核对结果","范围"],[[meta["name"],summary,"静态检查，不重新计算公式。请结合表头核对业务含义。"]],"检查摘要")
    items=excel.custom(["级别","位置","编号","说明","原公式或错误值"],
                       [[labels[level],*parts] for level,*parts in rows],"检查明细")
    out=excel.workbook([checks,items],"全工作簿",trial(u))
    return saved(u,"检查清单_"+meta["name"].rsplit(".",1)[0][:72],out,summary)

def run(s,u,tool,args):
    need(ai_access.permitted(u,tool),"未开放该技能或相关表格",403,"FORBIDDEN")
    if tool=="accio_workbook_check":return workbook(u,args)
    if tool=="accio_ad_monitor":return advertising(s,u,args)
    if tool in ("accio_inquiry_check","accio_inquiry_files"):return inquiries(s,u,args,tool=="accio_inquiry_files")
    raise Rule("未安装此技能",404,"NOT_FOUND")
