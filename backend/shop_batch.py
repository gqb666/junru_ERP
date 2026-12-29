"""Private shop chat operations. A script only receives projected table values.
Authentication, connectors and file writes stay in the application process.
"""
import asyncio
import base64
from datetime import date, timedelta
import json
import re
import zlib

import anyio
from sqlalchemy import select

from agent import merchant
from agent.extended_schemas import SHOP
from agent.toolkit import TOOLS, check
from . import (agent_tasks, ai_access, artifacts, cloud, commerce, config, db, excel, merchant_inquiries as mi,
               query_runtime, shop_agent, store_analytics as sa, tool_recovery, table_details)
from .core import Rule, day, need
from .grids import Table
from .models import Draft

NAME = "batch_shop_data"
LABEL = "批量处理店铺数据"
BOOK = "create_workbook"
DETAIL = shop_agent.DETAIL
# Single-store reports with explicit dates or ranges. No chat text, raw MCP, SQL or writes.
READS = frozenset(k for k in SHOP if k.startswith("shop_1688_")
                  and "store" in TOOLS[k]["inputSchema"]["properties"]
                  and {"date","start"} & TOOLS[k]["inputSchema"]["properties"].keys())
ID_FIELD = "商家ID"


def definition(turn):
    fields = {
        "source": dict(type="string",enum=["previous","current","inputs"],
                       description="复用本会话最近一次数据或本轮已有结果。追问补列优先 previous。需上次脚本处理前的底表用 inputs。"),
        "primary_table":dict(type="string",minLength=1,description="结果中用户最关心的工作表全名，用于聊天预览和 Excel 打开位置。"),
        "tables": dict(type="array",items=dict(type="string"),description="按原表名选择，默认全部。"),
        "columns": dict(type="array",items=dict(type="string"),uniqueItems=True,minItems=1,
                        description="按原列名选列。对脚本输入也生效。"),
        "offset": dict(type="integer",minimum=0,description="翻阅单张已保存表格的起始行，传 next_offset。不会修改原表或导出范围。"),
        "limit": dict(type="integer",minimum=1,maximum=100,description="每次读取的行数，默认 100。"),
        "queries": dict(type="array",minItems=1,items=dict(type="object",additionalProperties=False,
            required=["tool","stores","start","end"],properties=dict(
                tool=dict(type="string",enum=sorted(READS & turn.allowed)),
                stores=dict(type="array",items=dict(type="string"),minItems=1,uniqueItems=True),
                start=dict(type="string",format="date"),end=dict(type="string",format="date"),
                params=dict(type="object",description="原查询工具的可选筛选参数，不含店铺、日期、分页。"))),
            description="每种数据一次给出全部店铺和完整区间。服务端执行日接口循环或区间查询。可与已有表组合。"),
        "progress":dict(type="string",maxLength=28),
    }
    if DETAIL in turn.allowed:
        from .inquiry_overlap import parameters
        if turn.shop_names:
            fields["inquiries"] = parameters(turn.shop_names)
        fields["merchant_ids"]=dict(type="boolean",description="按店铺补商家ID。买家使用旺旺账号。")
    if BOOK in turn.allowed:
        fields["export"]=dict(type="string",minLength=1,maxLength=70,description="需要 Excel 时给出文件标题。")
    if turn.batch.compute:
        fields["source"]["enum"].extend(["results","provided"])
        fields["source"]["description"]+=" 处理本轮已返回的普通查询或附件用 results。只用用户提供的数据写脚本时用 provided，数据写入脚本。"
        fields["code"]=dict(type="string",minLength=1,maxLength=120000,
            description="隔离 Python 3 标准库。data 为表列表，每表 title、columns、rows。用 print(json.dumps(...,ensure_ascii=False)) 输出 {title,columns,rows} 或这些对象的列表，可附与列等长的 formats，取值 s、#、¥、%（0 到 1 的小数）。禁止文件和网络操作。")
    return dict(type="function",function=dict(name=NAME,description="全量读取多店、跨日数据，复用或计算已有表格。选 queries 批量查询，inquiries 逐日合并账号，或 source 复用结果。可写 code 自定义处理或直接导出。",
        parameters=dict(type="object",properties=fields,additionalProperties=False)))


def validate(turn, args):
    need((turn.shop or getattr(turn,"full_access",False)) and NAME in turn.allowed and turn.batch,"当前会话没有批处理权限。",403)
    shape=definition(turn)["function"]["parameters"]
    need(set(args)<=set(shape["properties"]),"批处理参数未开放。",403)
    check(NAME,args,catalog={NAME:dict(inputSchema=shape)})
    need(args.get("source") or args.get("queries") or args.get("inquiries"),"请指定数据来源或查询范围。")
    if "inquiries" in args:
        need(not ({"source", "queries"} & args.keys()),
             "inquiries 本身已指定本期来源，不需要再传 source 或 queries。", 422, "BATCH_INPUT")
    if args.get("source") in ("provided","results"):
        need(args.get("code") and not args.get("queries"),"通用计算请提供代码，单独执行取数。",422,"BATCH_INPUT")
    if "offset" in args or "limit" in args:
        need(args.get("source") and len(args.get("tables",[]))==1 and not ({"queries","merchant_ids","export","code"}&args.keys()),
             "翻页时只传数据来源、单张表名和分页参数。")
    if "code" in args:
        need(turn.batch.compute,"未开放云端计算。",403)
    if args.get("merchant_ids"):
        need(DETAIL in turn.allowed,"未开放询盘明细。",403)
    return args


def dataset(t):
    return dict(title=t.title,columns=t.columns,rows=t.rows,formats=t.formats)


def sheet(d):
    return Table("shop_batch",d["title"],d["columns"],d["rows"],d["formats"],[])


class Workspace:
    def __init__(self, u, allowed, history):
        self.compute = ai_access.permitted(u,"run_python")
        self.calculated=False
        self.request = None
        self.samples = {}
        self.audit=None
        self.results=[]
        self.tables=[]
        self.ids={}
        self.tools=set()
        self.inputs=[]
        self.prior=None
        self.old=None
        self.fetched={}
        self.pages={}
        self.warnings=set()
        for doc,msg in history:
            meta=msg.get("batch")
            if meta:
                if set(meta["tools"])<=allowed and (not meta.get("script") or self.compute):
                    self.prior=(doc.id,meta)
                break
            # Only a workbook bound to this visible turn can supply rows.
            # User uploads, external tools and raw ledger exports are excluded.
            generated=msg.get("generated_table")
            if generated and generated["tool"] in allowed:
                self.prior=(doc.id,dict(tools=[generated["tool"]],legacy=generated))
                break
            # Compatibility with built-in reports saved before table snapshots.
            if (DETAIL in allowed and BOOK in allowed and
                any(s.get("title") in ("按旺旺账号合并各店询盘","合并对话和 CRM 询盘记录") for s in msg.get("steps",[]))):
                source=next((s for s in msg.get("sources",[]) if s.get("tool")==BOOK and s.get("file_id")),None)
                if source:self.prior=(doc.id,dict(tools=[DETAIL,BOOK],legacy=source))
                break
        self.script=False
        self.exported=False
        self.focus=0

    def hint(self):
        if self.audit:
            text=self.audit.instruction()
            if self.compute:
                text+=" 可用 source=inputs 自编脚本处理完整底表，或用 current 继续处理结果。"
                if self.calculated:text+=" 脚本已通过核对，导出或翻阅用 current，不要重复计算。"
                if self.exported:text+=" 已生成工作簿。"
            return text+" inputs 列定义："+config.serialize(manifest(self.inputs))+" current："+config.serialize(manifest(self.tables))
        if self.tables:return "本轮 current 可用表："+config.serialize(manifest(self.tables))+"，inputs 底表："+config.serialize(manifest(self.inputs))
        if self.prior:
            meta=self.prior[1]
            if "legacy" in meta:return "可用 previous 读取本会话上次生成的工作簿。先核对工作表和列名再处理。"
            return "本会话 previous 可用表："+config.serialize(meta["tables"])+"，inputs 底表："+config.serialize(meta.get("inputs",[]))
        return "没有可复用的上轮表格。"

    def restore(self, turn):
        need(self.prior,"本会话没有可复用的表格。")
        key,meta=self.prior
        with db.Session() as s:
            u=turn.verify(s)
            assert_rights(u,turn,set(meta["tools"]),meta.get("script"))
            from . import chat
            doc=s.scalar(select(Draft).where(Draft.id==key,Draft.actor_id==turn.actor,
                Draft.kind==(shop_agent.KIND if turn.shop else chat.KIND),Draft.model_name==turn.thread,Draft.fingerprint==turn.scope))
            need(doc and doc.origin==turn_origin(turn),"原会话已删除或不可用。",403)
            if self.old is None:
                if "legacy" in meta:
                    self.old=table_details.file_tables(u,meta["legacy"],0,all_sheets=True)
                    for t in self.old:
                        if "核对状态" in t["columns"]:
                            i=t["columns"].index("核对状态")
                            self.warnings.update(str(r[1])+" "+str(r[0]) for r in t["rows"] if r[i]!="已核对")
                else:
                    state=table_details.unpack(doc,meta)
                    self.old=state["tables"]
                    if not self.inputs:self.inputs=state.get("inputs",[])
                    self.ids.update(state["ids"])
                    self.warnings.update(state["warnings"])
            self.focus=meta.get("focus",0)
            self.tools.update(meta["tools"])
            self.script |= bool(meta.get("script"))
            return self.old

    def persist(self, turn, msg):
        if not self.tables:return
        data=config.serialize(dict(tables=self.tables,inputs=self.inputs,ids=self.ids,warnings=sorted(self.warnings))).encode()
        packed=base64.b64encode(zlib.compress(data,level=3)).decode("ascii")
        block=config.encrypt(packed)
        turn.archive.blocks["batch"]=block
        msg["batch"]=dict(focus=self.focus,snapshot_export=self.exported,tables=manifest(self.tables),inputs=manifest(self.inputs),tools=sorted(self.tools),script=self.script,
                          exported=any(x.get("tool")==BOOK for x in turn.evidence.sources),
                          hash=config.hash_body(block))

    def remember(self, name, args, data):
        if name not in SHOP or data.get("action")=="inquiry_messages" or "rows" not in data:return
        # Only promote a complete contiguous series of actual tool pages.
        key=(name,config.serialize({k:v for k,v in args.items() if k not in ("offset","limit")}))
        offset=data.get("offset",0)
        if not offset:self.pages[key]=[]
        rows=self.pages.get(key)
        if rows is None or len(rows)!=offset:return
        rows.extend(data["rows"])
        if data.get("more") or len(rows)!=data.get("total"):return
        del self.pages[key]
        self.tools.add(name)
        self.tables.append(project(data|dict(rows=rows)))
        if any(flag in data.get("note","") for flag in ("不全","不完整","缺失")):
            self.warnings.add(data["store"]+" "+data["window"])


def turn_origin(turn):
    from . import agent_space
    return agent_space.thread_origin(turn.profile.get("id"),turn.shop)


def manifest(tables):
    return [dict(title=d["title"],columns=d["columns"],count=len(d["rows"])) for d in tables]


def assert_rights(u,turn,tools,script):
    need((turn.shop or getattr(turn,"full_access",False)) and tools<=turn.allowed and tools<=ai_access.allowed_tools(u)
         and (not script or ai_access.permitted(u,"run_python")),"数据或脚本权限已变化。",403,"FORBIDDEN")


def project(data):
    cols=data["columns"]
    extra=[(label,data[key]) for label,key in (("店铺","store"),("查询期间","window")) if label not in cols]
    return dict(title=data["title"],columns=[k for k,_ in extra]+cols,
                rows=[[v for _,v in extra]+list(row) for row in data["rows"]],
                formats=["s"]*len(extra)+data["formats"])


def query_plan(turn, queries):
    planned={}
    # The platform cannot settle the current day or future dates.  A request
    # for the current calendar month commonly arrives as YYYY-MM-01 through
    # YYYY-MM-31, so clamp only the unqueryable tail and keep past ranges
    # untouched.  This avoids turning a valid monthly task into a hard
    # "请核对批量查询期间" failure.
    today=date.fromisoformat(day())
    latest=today-timedelta(days=1)
    for q in queries:
        name=q["tool"]
        need(name in READS & turn.allowed,"没有该报表的权限。",403)
        start,end=date.fromisoformat(q["start"]),date.fromisoformat(q["end"])
        if end>latest and start<=latest:
            end=latest
            q=dict(q,end=str(end))
            turn.batch.warnings.add(f"{name} 已按最近可结算日期 {end} 查询")
        need(start<=end<=today,"请核对批量查询期间。")
        period=dict(start=q["start"],end=q["end"])
        turn.scope_state._check_calendar(period)
        if period not in turn.scope_state.dates:turn.scope_state.dates.append(period)
        params=q.get("params",{})
        props=TOOLS[name]["inputSchema"]["properties"]
        need(set(params)<=props.keys()-{"store","stores","date","start","end","offset","limit"},
             "请只提供该报表支持的筛选条件。")
        for label in q["stores"]:
            store=sa.store_name(label,False)
            need(store in turn.shop_names,"店铺不可用。",403)
            cursor=start
            while cursor<=end:
                values=dict(params,store=store)
                if "date" in props:
                    values.update(date=str(cursor))
                    cursor+=timedelta(days=1)
                else:
                    last=min(end,cursor+timedelta(days=30))
                    values.update(start=str(cursor),end=str(last))
                    cursor=last+timedelta(days=1)
                check(name,values)
                planned[name,config.serialize(dict(sorted(values.items())))]=values
    return planned


def fetch(turn,name,values):
    with db.Session() as s:
        assert_rights(turn.verify(s),turn,{name},False)
    action=name.removeprefix("shop_1688_")
    if name in merchant.AD_TOOLS:
        data=turn.plans.run(action,values,full=True)
    else:
        data=sa.run(action,values,full=True,original=name==DETAIL,exclude_joint=True)
    if action in merchant.DIRECT:
        # Each daily report has already passed the connector's numeric projection.
        projection=json.loads(data["report_json"])
        metrics=[]
        def flatten(row,path):
            for k,v in row.items():
                label=path+k
                if isinstance(v,dict):flatten(v,label+" / ")
                else:metrics.append([label,v])
        flatten(projection,"")
        data=dict(store=values["store"],window=values["date"],title=merchant.SPECS[action].title,
                  rows=metrics,columns=["指标","数值"],formats=["s","s"],total=len(metrics))
    need("rows" in data and len(data["rows"])==data["total"],"区间明细未取全。",422,"BATCH_INPUT")
    return data


async def collect(turn,plan,progress):
    batch=turn.batch
    entries=iter(plan.items())
    done=0
    warnings=set()
    partial_codes={"CONNECTOR_PROVIDER_FAILED","SHOP_FAILED","RANK_UNAVAILABLE"}
    async def worker():
        nonlocal done
        for key,values in entries:
            if key not in batch.fetched:
                for retry in range(2):
                    try:
                        async with query_runtime.slot(turn.actor,turn.concurrency,True):
                            batch.fetched[key]=await anyio.to_thread.run_sync(fetch,turn,key[0],values)
                        break
                    except Rule as exc:
                        retryable=exc.code in tool_recovery.TRANSIENT
                        if retry==0 and retryable:
                            await asyncio.sleep(.5)
                            continue
                        if retryable or exc.code in partial_codes:
                            # One unavailable day/store must not discard every
                            # other authorized batch result. Record the gap and
                            # let the model decide how to complete or report it.
                            label=values.get("date") or values.get("start","")
                            warnings.add(f"{values.get('store','')} {label} 未返回：{exc.message}".strip())
                            batch.fetched.pop(key,None)
                            break
                        raise
            done+=1
            progress(f"{done}/{len(plan)} · "+values["store"])
    tasks=[asyncio.create_task(worker()) for _ in range(min(len(plan),turn.concurrency,query_runtime.STORE_SLOTS))]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    groups={}
    for key in plan:
        if key not in batch.fetched:continue
        data=batch.fetched[key]
        tab=project(data)
        group=groups.setdefault((key[0],tuple(tab["columns"])),tab|dict(rows=[]))
        group["rows"].extend(tab["rows"])
        note=data.get("note","")
        if "不全" in note or "不完整" in note or "缺失" in note:
            warnings.add(data["store"]+" "+data["window"])
    batch.tools.update(k[0] for k in plan)
    return list(groups.values()),sorted(warnings)


def merchant_id(turn,store):
    """Use the explicit seller field, never the connection key, CRM buyer or a nickname."""
    with db.Session() as s:
        assert_rights(turn.verify(s),turn,{DETAIL},False)
    link=sa.authorized(store,False)
    end=date.fromisoformat(day())+timedelta(days=1)
    filters=[dict(field="last_inquiry_time",op=op,value=str(dt)+" 00:00:00")
             for op,dt in ((">=",end-timedelta(days=30)),("<",end))]
    rows=[]
    page_size=50
    for page in range(1,201):
        try:
            result=commerce.rpc("call",generation=link["generation"],shop=link["key"],name="customer_list",
                                args=dict(filters=filters,pageNum=page,pageSize=page_size))
        except Rule as exc:
            if exc.status in (401,403) or exc.code in mi.FAILED:raise
            return None
        if not isinstance(result,dict) or result.get("success") is not True or not isinstance(result.get("data"),list):
            return None
        current=result["data"]
        rows.extend(current)
        total=result.get("total")
        total_pages=result.get("totalPage")
        if total_pages and page>=total_pages:break
        if total and len(rows)>=total:break
        if len(current)<page_size:break
    else:
        return None
    commerce.verify_snapshot(link)
    ids={sa.code(r.get("sellerId")) for r in rows if isinstance(r,dict)}-{None,"0"}
    return next(iter(ids)) if len(ids)==1 else None


async def enrich(turn,tables):
    batch=turn.batch
    labels={k:name for name in turn.shop_names for k in (name,name.removeprefix("1688"))}
    links=[]
    required=set()
    for table in tables:
        cols=table["columns"]
        positions=[]
        for i,key in enumerate(cols):
            if key in ("店铺","店铺甲","店铺乙","店铺名称"):
                positions.append((i,ID_FIELD+key.removeprefix("店铺").replace("名称","")))
                required.update(labels[r[i]] for r in table["rows"] if r[i] in labels)
        links.append(positions)
    need(required,"原表没有可匹配的授权店铺列。",422,"BATCH_INPUT")
    batch.tools.add(DETAIL)

    async def lookup(store):
        if store not in batch.ids:
            async with query_runtime.slot(turn.actor,turn.concurrency,True):
                seller=await anyio.to_thread.run_sync(merchant_id,turn,store)
                if seller:batch.ids[store]=seller
    tasks=[asyncio.create_task(lookup(s)) for s in required]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    result=[]
    for table,positions in zip(tables,links):
        columns=list(table["columns"])
        formats=list(table["formats"])
        rows=[list(r) for r in table["rows"]]
        for i,name in positions:
            if name not in columns:
                columns.append(name)
                formats.append("s")
                for row in rows:row.append(None)
            idx=columns.index(name)
            for row in rows:row[idx]=batch.ids.get(labels.get(row[i]))
        result.append(dict(title=table["title"],columns=columns,formats=formats,rows=rows))
    return result,{s:batch.ids.get(s) for s in sorted(required)}


def select_tables(tables,args):
    wanted=args.get("tables")
    if wanted:
        need(set(wanted)<={t["title"] for t in tables},"请按可用表名选择数据。",422,"BATCH_INPUT")
        tables=[t for t in tables if t["title"] in wanted]
    need(tables,"本轮还没有可用表格。",422,"BATCH_INPUT")
    columns=args.get("columns")
    if not columns:return tables
    out=[]
    for t in tables:
        need(set(columns)<=set(t["columns"]),"所选表中没有指定列，请核对表名和列名。",422,"BATCH_INPUT")
        ix=[t["columns"].index(k) for k in columns]
        out.append(dict(title=t["title"],columns=columns,formats=[t["formats"][i] for i in ix],
                        rows=[[r[i] for i in ix] for r in t["rows"]]))
    return out


def parse_tables(value):
    if isinstance(value,dict) and len(value)==1 and ("sheets" in value or "tables" in value):
        value=next(iter(value.values()))
    if isinstance(value,dict):value=[value]
    need(isinstance(value,list) and 1<=len(value)<=30,"脚本需返回表格。",422,"BATCH_INPUT")
    result=[]
    for idx,item in enumerate(value,1):
        need(isinstance(item,dict),"脚本每张表需要标题。",422,"BATCH_INPUT")
        raw_title = str(item.get("title") or f"分析结果{idx}").strip()
        need(bool(raw_title),"脚本每张表需要标题。",422,"BATCH_INPUT")
        title = raw_title[:31]
        cols,rows=item.get("columns"),item.get("rows")
        need(isinstance(cols,list) and isinstance(rows,list),"列名和数据行均须为数组。",422,"BATCH_INPUT")
        for number,row in enumerate(rows,1):
            if not isinstance(row,list) or len(row)!=len(cols):
                raise Rule(f"第 {number} 行与表头不一致，表头有 {len(cols)} 列，每行请按相同顺序输出，空值用 null。",422,"BATCH_INPUT")
        table=excel.custom(cols,rows,title)
        if "formats" in item:
            fmts=item["formats"]
            need(isinstance(fmts,list) and len(fmts)==len(cols) and all(f in ("s","#","¥","%") for f in fmts)
                 and all(f=="s" or x is None or type(x) in (int,float) for row in rows for f,x in zip(fmts,row)),
                 "formats 每列填写 s、#、¥ 或 %，数值列只允许数字或 null。",422,"BATCH_INPUT")
            table.formats[:]=fmts
        result.append(dataset(table))
    return result


def _coerce_script_output(raw: str):
    """Accept native Python stdout (table JSON, list of dicts, plain dict, or text)."""
    text = (raw or "").strip()
    need(bool(text), "脚本未输出任何内容。请使用 current 修正后重试。", 422, "BATCH_INPUT")
    if text.startswith("```") and text.endswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text[:-3], flags=re.I).strip()
    try:
        value = json.loads(text)
    except (ValueError, TypeError, RecursionError, OverflowError):
        return parse_tables([{"title": "脚本输出", "columns": ["输出"], "rows": [[text[:24000]]]}])
    # 1. Native {title, columns, rows} or list of such tables
    try:
        return parse_tables(value)
    except (Rule, ValueError, TypeError):
        pass
    # 2. List of record dicts -> auto-convert to table
    if isinstance(value, list) and value and all(isinstance(r, dict) for r in value):
        cols = list(dict.fromkeys(k for r in value for k in r.keys()))
        if cols:
            rows = [[r.get(c) if type(r.get(c)) in (str, int, float, bool, type(None))
                     else json.dumps(r.get(c), ensure_ascii=False) for c in cols] for r in value]
            return parse_tables([{"title": "分析结果", "columns": [str(c) for c in cols], "rows": rows}])
    # 3. Plain key-value dict -> auto-convert to 2-column table
    if isinstance(value, dict) and value:
        rows = [[str(k), v if type(v) in (str, int, float, bool, type(None))
                 else json.dumps(v, ensure_ascii=False)] for k, v in value.items()]
        return parse_tables([{"title": "分析结果", "columns": ["指标", "数值"], "rows": rows}])
    # 4. Any other JSON literal
    return parse_tables([{"title": "脚本输出", "columns": ["输出"], "rows": [[text[:24000]]]}])


def calculate(turn,code,tables):
    with db.Session() as s:
        assert_rights(turn.verify(s),turn,turn.batch.tools,True)
    # Code never executes in the web process. The isolated worker has no network or credentials.
    data=[{k:t[k] for k in ("title","columns","rows")} for t in tables]
    try:
        from . import execution_profile, project_shell
        result=(project_shell.require_inline_success(project_shell.run_inline(turn,code,data))
                if execution_profile.vm_only()
                else cloud.request(dict(action="python",entry="tables",code=code,data=data)))
        return _coerce_script_output(result.get("stdout", ""))
    except Rule as exc:
        if exc.code=="JOB_FAILED" or exc.status==422:
            raise Rule(exc.message+" 请调整代码或选择必要列后重新计算，使用 current 复用已取数据。",422,"BATCH_INPUT") from None
        raise
    except (ValueError,TypeError,RecursionError,OverflowError):
        raise Rule("脚本输出解析失败，请使用 current 修正后重试。",422,"BATCH_INPUT") from None


def primary(tables,args,default):
    name=args.get("primary_table")
    if name:
        matches=[i for i,t in enumerate(tables) if t["title"]==name]
        need(len(matches)==1,"primary_table 应填写唯一的结果表名。",422,"BATCH_INPUT")
        return matches[0]
    if args.get("code") or args.get("tables") or args.get("queries") or args.get("source")=="inputs":return 0
    return default if 0<=default<len(tables) else 0


def export(turn,tables,title,partial,focus):
    stamp="已核样本，部分来源不全" if partial else "1688 店铺数据"
    payload=excel.workbook([sheet(t) for t in tables],stamp,trial=False,focus=focus)
    with db.Session() as s:
        u=turn.verify(s)
        assert_rights(u,turn,turn.batch.tools|{BOOK},turn.batch.script)
        return artifacts.save(u,title.removesuffix(".xlsx")+".xlsx",payload)


async def execute(turn,args,progress,*,context=None):
    validate(turn,args)
    batch=turn.batch
    before=set(batch.fetched)
    known_ids=set()
    source=args.get("source")
    tables=[]
    reports = []
    reads = 0
    comparison = ""
    if "inquiries" in args:
        from . import chat, inquiry_overlap
        spec = inquiry_overlap.request(turn, args["inquiries"], args.get("export"), date.fromisoformat(chat.day()))
        report, reads = await inquiry_overlap.collect(turn, spec, progress, context)
        batch.inputs = [dataset(t) for t in report.inputs()]
        batch.tables = batch.inputs
        batch.focus = 0
        batch.exported = False
        if spec.view == "overlap":
            comparison = report.answer()
            if not args.get("code"):
                batch.tables = [dataset(t) for t in report.sheets()]
                batch.focus = 4 if spec.buyers == "all" else 3 if report.repeated else 0
        tables.extend(batch.tables)
        reports = [dict(store=store, start=str(spec.start), end=str(spec.end)) for store in spec.stores]
    elif args.get("queries") or source in ("provided", "results", "previous"):
        # An unrelated result in this turn does not inherit a prior comparison.
        batch.audit = None
    if source=="results":
        facts=agent_tasks.results(batch.results)
        batch.tools.update(f["tool"] for f in facts if f["tool"] in READS)
        tables=[dict(title="本轮结果",columns=["工具","结果JSON"],formats=["s","s"],
                     rows=[[f["tool"],config.serialize(f["data"])] for f in facts])]
    if source=="previous":
        tables.extend(await anyio.to_thread.run_sync(batch.restore,turn))
    if source=="current":tables.extend(batch.tables)
    if source=="inputs":
        if not batch.inputs:await anyio.to_thread.run_sync(batch.restore,turn)
        tables.extend(batch.inputs)
    plan=query_plan(turn,args.get("queries",[]))
    more,warnings=await collect(turn,plan,progress)
    tables.extend(more)
    merchants={}
    if args.get("merchant_ids"):
        progress("按店铺匹配商家ID")
        known_ids=set(batch.ids)
        tables,merchants=await enrich(turn,tables)
    transient=source in ("provided","results")
    if not transient and args.get("code") and not batch.audit and (not batch.inputs or args.get("queries")):batch.inputs=tables
    if source!="provided":tables=select_tables(tables,args)
    # A failed computation or a preview of a single tab must not destroy a
    # previously completed workbook. Keep the first input for a repair.
    if not batch.tables and not transient:batch.tables=tables
    batch.warnings.update(warnings)
    if args.get("code"):
        progress("隔离运行数据处理脚本")
        async with query_runtime.slot(turn.actor,turn.concurrency,False):
            tables=await anyio.to_thread.run_sync(calculate,turn,args["code"],tables)
    focus=primary(tables,args,batch.focus)
    if batch.audit and (args.get("code") or (args.get("export") and batch.calculated)):
        checked=batch.audit.check(tables)
        if checked is not None:focus=checked
    if args.get("code"):
        batch.script=True
        batch.calculated=True
    await anyio.to_thread.run_sync(turn.checkpoint)
    total=sum(len(t["rows"]) for t in tables)
    summary=("复用会话数据 · " if source else "")+f"{len(tables)} 张表 · {total} 行"
    if args.get("export"):
        progress("核对工作表并生成 Excel")
        title = args["export"]
        if batch.audit and batch.audit.gaps and "已核样本" not in title:
            title = title.removesuffix(".xlsx")[:62] + " · 已核样本"
        item=await anyio.to_thread.run_sync(export,turn,tables,title,bool(batch.warnings),focus)
        turn.evidence.sources.append(dict(title=item["name"],file_id=item["id"],file_kind="xlsx",
                                          tool=BOOK,month=turn.month))
        summary+=" · 已生成 Excel"
    if not ("offset" in args or "limit" in args) and (not batch.exported or args.get("export")):
        batch.tables=tables
        batch.focus=focus
    if args.get("export"):batch.exported=True
    dates={a["date"] for a in plan.values() if "date" in a}
    periods=list(reports)
    for v in sorted(plan.values(),key=lambda q:(q["store"],q.get("date") or q["start"])):
        start,end=v.get("date") or v["start"],v.get("date") or v["end"]
        if periods and periods[-1]["store"]==v["store"] and (date.fromisoformat(start)-date.fromisoformat(periods[-1]["end"])).days<=1:
            periods[-1]["end"]=max(periods[-1]["end"],end)
        else:periods.append(dict(store=v["store"],start=start,end=end))
    if dates:summary+=f" · 涉及 {len(dates)} 个日期"
    if batch.warnings:summary+=" · 部分来源不全"
    return dict(summary=summary,comparison=comparison,reads=reads+len(set(batch.fetched)-before)+len(set(merchants)-known_ids),reused=bool(source) or bool(reports and not reads),
                verified_periods=periods,
                verified_stores=sorted({v["store"] for k,v in plan.items() if k in batch.fetched} | {p["store"] for p in reports}),
                script=bool(args.get("code")),exported=bool(args.get("export")),merchants=merchants,
                primary_table=tables[focus]["title"],incomplete=len(batch.warnings),gaps=sorted(batch.warnings),
                tables=preview(tables,args.get("offset",0),args.get("limit",100)))


def preview(tables,offset,limit):
    """Keep model context bounded, independent of workbook and on-screen rows."""
    result=[]
    # Even a single very wide row must advance the cursor.
    budget=max(6000,48000//max(1,len(tables)))
    for t,m in zip(tables,manifest(tables)):
        rows=[]
        used=0
        for row in t["rows"][offset:offset+limit]:
            size=len(config.serialize(row))
            if rows and used+size>budget:break
            used+=size
            rows.append(row)
        end=offset+len(rows)
        item=m|dict(offset=offset,rows=rows,more=end<m["count"])
        if item["more"]:item["next_offset"]=end
        result.append(item)
    return result


def coalesce(turn,pending):
    """Fold consecutive default daily calls into one batch without filling skipped dates."""
    if not pending:return pending
    groups={}
    for item in pending:
        args=item["arguments"]
        if (item["name"] not in READS or set(args)!={"store","date"}
            or not isinstance(args["store"],str) or not isinstance(args["date"],str)):return pending
        try:stamp=date.fromisoformat(args["date"])
        except ValueError:return pending
        groups.setdefault((item["name"],args["store"]),set()).add(stamp)
    if not any(len(dates)>1 for dates in groups.values()):
        return pending
    queries=[]
    for (name,store),dates in groups.items():
        for stamp in sorted(dates):
            if queries and queries[-1]["tool"]==name and queries[-1]["stores"]==[store] and (
                    stamp-date.fromisoformat(queries[-1]["end"])).days==1:
                queries[-1]["end"]=str(stamp)
            else:queries.append(dict(tool=name,stores=[store],start=str(stamp),end=str(stamp)))
    return [dict(name=NAME,arguments=dict(queries=queries),caption="合并日期并批量查询")]
