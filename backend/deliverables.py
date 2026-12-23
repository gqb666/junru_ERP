"""Server-side commitments survive replanning. Never infer multiple deliveries from one receipt."""
from datetime import date
from io import BytesIO
import re
from . import artifacts,agent_tasks,db

DIRECTORY={"search_capabilities","batch_read_tools","list_1688_stores","search_skills","load_skill","search_1688_tools","inspect_tables","task_plan",
           "search_accio_tools","describe_accio_tool","remember_preference","prepare_business_draft"}
SKIP=re.compile("如何|怎么用|不要(?:执行|查|导出|生成)|仅解释|仅举例|只要代码|示例代码|无需(?:查询|导出)")
FILE_COUNT=re.compile(r"([两二三四五六七八九\d]+)(?:个|份)(?:单独的?|不同的?|独立的?)?(excel|xlsx|工作簿|表格文件|文件)",re.I)


def targets(turn):
    """Extract unambiguous minimums independently of the model's optional plan."""
    text=re.sub(r"\s+","",turn.text)
    if SKIP.search(text):return
    if re.search(r"(?:导出|生成|制作|做成|做个|输出|下载|给我|保存为).{0,30}(?:xlsx|excel|工作簿)|(?:excel|xlsx|工作簿).{0,8}(?:导出|下载|生成)",text,re.I):
        if agent_tasks.wants_file(text) and not re.search(r"(?:读取|查看|检查|解析|根据|参考|使用|打开|按)(?:上传的|这个|这个附件的|我的)?(?:excel|xlsx)",text,re.I):
            turn.task.expect("file/xlsx","交付 Excel 工作簿")
    if FILE_COUNT.search(text) and re.search("交付|导出|生成|制作|输出|保存为",text) and not turn.task.required.get("file/xlsx"):
        turn.task.expect("file","逐份交付文件")
    if turn.shop and len(turn.shop_names)>1 and re.search(r"询盘|经营|广告|投放|流量|业绩|回款|营业额",text):
        names=[k for k in turn.shop_names if k.removeprefix("1688") in text]
        if re.search("三家店|三店|全部店铺|所有店铺|各个店铺",text) and (len(turn.shop_names)==3 or not re.search("三家店|三店",text)):
            names=list(turn.shop_names)
        if len(names)>1 and not re.search("无需查|只看|仅看|只查|不含|排除|示例|模板设计|话术",text):
            for k in names:turn.task.expect("store/"+k,"核实"+k+"数据")


def files(turn):
    seen=set()
    for s in turn.evidence.sources:
        key=s.get("file_id")
        if not key or key in seen or (s.get("tool")=="project_export" and s.get("revision")!=turn.project_version):continue
        seen.add(key)
        yield key,s


def check_files(turn):
    """Read back each generated blob with the current grant. No bytes in the journal."""
    sources=list(files(turn))
    if not sources:return
    from openpyxl import load_workbook
    from zipfile import ZipFile
    with db.Session() as s:
        u=turn.verify(s)
        for key,src in sources:
            if key in turn.task.verified:continue
            try:
                meta,body=artifacts.read(u,key)
                ext=meta["kind"]
                if ext!=src["file_kind"] or len(body)!=meta["size"] or not body:continue
                item=dict(kind=ext,name=meta["name"],sheets=[],fields=[])
                if ext=="xlsx":
                    from cloud.workbook_review import formula_issues
                    book=load_workbook(BytesIO(body),read_only=True,data_only=False,keep_links=False)
                    try:
                        if not book.sheetnames:continue
                        item["sheets"]=book.sheetnames
                        names={v.casefold() for v in book.sheetnames}
                        for sheet in book:
                            header=set()
                            for n,row in enumerate(sheet):
                                if any(c.data_type=="e" for c in row):raise ValueError("invalid cached formula")
                                for c in row:
                                    if c.data_type=="f" and any(code in ("F_REF","F_MISSING","F_EXT") for code,_ in
                                            formula_issues(getattr(c.value,"text",c.value),names,{})):
                                        raise ValueError("invalid formula")
                                if n<12:header.update(str(c.value)[:100] for c in row if c.value is not None)
                            if not header:raise ValueError("empty sheet")
                            item["fields"].extend(sorted(header)[:120])
                    finally:book.close()
                elif ext=="zip":
                    with ZipFile(BytesIO(body)) as archive:
                        if not archive.namelist() or archive.testzip():continue
                elif ext=="png" and not body.startswith(b"\x89PNG\r\n\x1a\n"):continue
                turn.task.verified[key]=item
            except Exception as exc:
                from .core import Rule
                if isinstance(exc,Rule) and exc.status in (401,403):raise
                # An unreadable output is not a successful delivery.
                continue


def coverage(turn,rec):
    data=rec["result"].get("data",{})
    names=getattr(turn,"shop_names",())
    source=data.get("store","")
    scopes=set()
    if not rec["tool"].startswith("shop_1688_") and rec["tool"] not in ("batch_shop_data","read_1688_tool"):return scopes
    if "rows" in data and "店铺" in data.get("columns",[]):
        col=data["columns"].index("店铺")
        status=data["columns"].index("取数状态") if "取数状态" in data["columns"] else None
        for row in data["rows"]:
            if len(row)<=col or status is not None and (len(row)<=status or re.search("失败|不可用|未授权",str(row[status]))):continue
            scopes.update(n for n in names if row[col] in (n,n.removeprefix("1688")))
    else:
        if rec["tool"].startswith("shop_1688_") or rec["tool"]=="read_1688_tool":
            scopes.update(n for n in names if n==source or n.removeprefix("1688")==source)
    if rec["tool"]=="batch_shop_data":
        scopes.update(data.get("verified_stores",()))
    return scopes


def periods(record,store):
    data=record["result"].get("data",{})
    values=record.get("resolved") or {}
    if record["tool"]=="batch_shop_data":
        return [(r["start"],r["end"]) for r in data.get("verified_periods",()) if r["store"]==store]
    params=values.get("params",{})
    match=re.findall(r"\d{4}-\d{2}-\d{2}",str(data.get("date") or data.get("window") or ""))
    if match:return [(match[0],match[-1])]
    if values.get("start") and values.get("end"):return [(values["start"],values["end"])]
    day=values.get("date") or params.get("date")
    return [(day,day)] if day else []


def covers(ranges,start,end):
    cursor=start.toordinal()
    for a,b in sorted(ranges):
        try:left,right=date.fromisoformat(a).toordinal(),date.fromisoformat(b).toordinal()
        except (ValueError,TypeError):continue
        if left>cursor:break
        cursor=max(cursor,right+1)
    return cursor>end.toordinal()


def checklist(turn,records,proofs):
    items=[i.copy() for i in turn.task.items]
    for proof,title in turn.task.required.items():
        if any(i["proof"]==proof or proof=="file" and i["proof"].startswith("file/") for i in items):continue
        generic=next((i for i in items if i["proof"]=="file"),None)
        if proof.startswith("file/") and generic is not None:
            generic["proof"]=proof
        else:items.append(dict(title=title,proof=proof))
    count=FILE_COUNT.search(turn.text.replace(" ",""))
    if count and ("file" in turn.task.required or "file/xlsx" in turn.task.required or agent_tasks.wants_file(turn.text)):
        try:minimum=int(count[1].translate(str.maketrans("两二三四五六七八九","223456789")))
        except ValueError:minimum=1
        key="file" if count[2]=="文件" else "file/xlsx"
        for i in range(sum(r["proof"].split("/")[0]=="file" if key=="file" else r["proof"]==key for r in items),min(minimum,100)):
            items.append(dict(title=f"交付第 {i+1} 份文件",proof=key))
    actual=[]
    stores=set()
    for rec in records:
        result=rec["result"]
        data=result.get("data",{})
        name=rec["tool"]
        if not result.get("success") or data.get("status") in ("unavailable","failed","error"):continue
        scoped=coverage(turn,rec)
        stores.update(scoped)
        if name in DIRECTORY or name in ("draw_chart","create_workbook","write_file","execute_script","run_python","project_command","project_shell","project_edit","project_export"):continue
        if name=="batch_shop_data" and not data.get("reads") and not data.get("reused"):continue
        for store in sorted(scoped) or [""]:
            actual.append((name,store,periods(rec,store),data.get("operation","")))
    if turn.batch:
        stores.update(d.get("store") for d in turn.batch.fetched.values())
        if turn.batch.audit:stores.update(turn.batch.audit.request.stores)
    requested=re.findall(r"(\d{4}-\d{2}-\d{2})\s*(?:到|至|–|—|~|～|-)\s*(\d{4}-\d{2}-\d{2})",turn.text)
    if len(requested)==1 and not (turn.batch and turn.batch.audit):
        try:start,end=map(date.fromisoformat,requested[0])
        except ValueError:pass
        else:
            for s in stores.copy():
                if not covers([r for _,store,dates,_ in actual if store==s for r in dates],start,end):stores.discard(s)
    docs=list(turn.task.verified.items())
    claimed=set()
    used=set()
    out=[]
    # Match constrained requests before broad ones without changing display order.
    indexed=sorted(enumerate(items),key=lambda pair:-sum(bool(pair[1].get(k)) for k in
                   ("filename","sheets","columns","store","operation","date")))
    for position,item in indexed:
        proof=item["proof"]
        title=item["title"]
        ok=proof in proofs
        if proof.startswith("store/"):ok=proof[6:] in stores
        elif proof=="file" or proof.startswith("file/"):
            ext=proof.partition("/")[2]
            ok=False
            for key,doc in docs:
                if key in used or ext and doc["kind"]!=ext:continue
                if item.get("filename") and item["filename"]!=doc["name"]:continue
                if set(item.get("sheets",()))-set(doc["sheets"]) or set(item.get("columns",()))-set(doc["fields"]):continue
                used.add(key)
                ok=True
                break
        elif proof=="query" or proof.startswith("tool/") and any(t[0]==proof[5:] for t in actual):
            required=item.get("store") or next((s for s in turn.shop_names if s.removeprefix("1688") in title),"")
            required_date=item.get("date") or ""
            op=item.get("operation") or ""
            ok=False
            for i,(tool,store,period,operation) in enumerate(actual):
                if i in claimed or proof.startswith("tool/") and proof[5:]!=tool:continue
                if required and required.removeprefix("1688")!=store.removeprefix("1688"):continue
                if required_date and not any(a<=required_date<=b for a,b in period) or op and op!=operation:continue
                if re.search("工商|征信|企业背调",title) and operation!="customer_88cha_company_query_data":continue
                claimed.add(i)
                ok=True
                break
        out.append((position,dict(title=title,proof=proof,done=ok)))
    return [row for _,row in sorted(out)]
