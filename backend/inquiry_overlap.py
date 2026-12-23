"""Authorized daily inquiry inputs and an independent reconciliation for cross-store reports."""
import asyncio
import re
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import combinations

import anyio

from . import (ai_access, artifacts, commerce, db, excel, merchant_inquiries as mi,
               query_runtime, shop_agent, store_analytics as sa, tool_recovery)
from .core import Rule, need
from .grids import Table


@dataclass(frozen=True)
class Request:
    stores: tuple
    start: date
    end: date
    export: bool

    def describe(self):
        schema="；".join(t.title+"（"+"、".join(t.columns)+"）" for t in Report(self,[]).inputs())
        return (f"本轮可直接按需读取 {'、'.join(self.stores)} {self.period} 两张底表，尚未取数。"
                f"通过 inspect_tables、batch_shop_data 或 execute_script 的 source=inputs 读取。按需自编脚本。无需重复 queries。表顺序和列如下。{schema}。"
                +INPUT_RULES)

    @property
    def period(self):
        return f"{self.start} 至 {self.end}"

    @property
    def days(self):
        return (self.end-self.start).days+1


def window(text, today):
    # Relative windows use the business clock, not the month selected on an ERP table.
    first = today.replace(day=1)
    if re.search("上个?月", text):
        end = first-timedelta(days=1)
        return end.replace(day=1), end
    if re.search("本月|这个月|当月", text):
        return first, today
    if "上周" in text or "上星期" in text:
        end = today-timedelta(days=today.weekday()+1)
        return end-timedelta(days=6), end
    if m := re.search(r"(?:近|过去)(\d{1,3})天", text):
        return today-timedelta(days=int(m[1])), today-timedelta(days=1)
    if "昨天" in text or "昨日" in text:
        return (today-timedelta(days=1),)*2
    if "今天" in text or "今日" in text:
        return today, today
    # Reject ambiguous multiple periods rather than silently expanding a partial month.
    date_part = r"(?:(20\d\d)[年./-])?(\d{1,2})[月./-](\d{1,2})(?:日|号)?"
    if m := re.search(r"(?<!\d)"+date_part+r"(?:至|到|~|～|—|-)"+date_part+r"(?!\d)",text):
        y = int(m[1] or today.year)
        return date(y,int(m[2]),int(m[3])), date(int(m[4] or y),int(m[5]),int(m[6]))
    if m := re.search(r"(?<!\d)"+date_part+r"(?:至|到|~|～|—|-)(\d{1,2})(?:日|号)(?!\d)",text):
        start = date(int(m[1] or today.year),int(m[2]),int(m[3]))
        return start, start.replace(day=int(m[4]))
    if m := re.search(r"(?<!\d)"+date_part+r"(?!\d)",text):
        if re.search(r"至|到|~|～|—|\d-",text[m.end():]):
            return None
        return (date(int(m[1] or today.year),int(m[2]),int(m[3])),)*2
    months = re.findall(r"(?<!\d)(?:(20\d\d)[年./-])?(\d{1,2})月份?(?!\d)", text)
    if len(months)==1:
        year, value = months[0]
        month = int(value)
        start = date(int(year) if year else today.year-(month>today.month), month, 1)
        return start, min(today, (start+timedelta(days=32)).replace(day=1)-timedelta(days=1))
    return None


def plan(turn, today):
    if not turn.shop or turn.attachments or shop_agent.DETAIL not in turn.allowed:
        return None
    text = re.sub(r"\s+", "", turn.text)
    if "询盘" not in text or not re.search(r"重[复叠]|交集|同时|同一|重合|多店询盘|也询盘|串店", text):
        return None
    if re.search(r"广告|同店|店内重复|同一天|仅CRM|只看|不要跨店|不跨店|环比|同比|每月|公式怎么|怎么计算|如何计算|图表|聊天记录|不含|排除|联营|剔除|不包括|按商品|按地区|按客服|只统计|按天对比|跨店下单", text, re.I):
        return None
    names = tuple(n for n in turn.shop_names if n.removeprefix("1688") in text)
    if len(names)<2 and not re.search(r"跨店|多店|各店|全店|所有店|其他店|其它店|别的店|[两二三23]个?家?店", text):
        return None
    if len(names)==1:
        return None
    if any(n in text and "1688"+n not in names for n in ("君如","君梦","智洁")):
        return "指定店铺未全部授权，无法按要求计算跨店重复率。"
    stores = names or turn.shop_names
    if re.search("[三3]个?家?店",text) and len(stores)!=3:
        return "需要三家店都已授权才能核对三店重复率。"
    if len(stores)<2:
        return "请确认要比较的已授权店铺。"
    if not names and re.search("[两二2]个?家?店", text) and len(stores)!=2:
        return "请说明要比较哪两家店。"
    try:
        period = window(text, today)
    except ValueError:
        period = None
    if not period:
        return None
    if not period[0] <= period[1] <= today:
        return "请核对日期，开始日不能晚于结束日，结束日不能晚于今天。"
    export = bool(re.search("excel|xlsx|导出|工作簿|下载|做.*表|制表", text, re.I)
                  and not re.search("不(?:用|要|需要|必)?(?:做|生成|制作)?(?:excel|导出|表格)", text, re.I))
    from .agent_tasks import export_formats
    kinds=export_formats(text)
    if kinds and "xlsx" not in kinds:export=False
    return Request(stores, *period, export)


@dataclass(frozen=True)
class Sample:
    store: str
    day: str
    chats: set
    crm: set
    chat_ok: bool
    crm_ok: bool
    sellers: tuple = ()
    details: tuple = ()

    @property
    def missing(self):
        return "、".join(label for label, ok in (("对话",self.chat_ok),("CRM",self.crm_ok)) if not ok)


def read_source(fn, link, day):
    for attempt in range(2):
        try:
            return fn(link, day)
        except Rule as exc:
            if exc.code in mi.FAILED or exc.status in (401,403):
                raise
            if attempt or exc.code not in tool_recovery.TRANSIENT:
                return (), False


def read_day(turn, store, link, day):
    turn.checkpoint()
    commerce.verify_snapshot(link)
    chats, chat_ok = read_source(mi.conversations, link, day)
    crm, crm_ok = read_source(mi.customers, link, day)
    commerce.verify_snapshot(link)
    seen=mi.observed(chats)
    buyers={key:mi.Buyer() for key in seen | set(crm)}
    for key in seen:buyers[key].chat=True
    for key,body in chats:buyers[key].add(body,day,False)
    for key,record in crm.items():buyers[key].crm=record
    return Sample(store, day, seen, set(crm), chat_ok, crm_ok, tuple(getattr(crm,"sellers",())),
                  tuple(buyers[key].row(key) for key in sorted(buyers)))


def ratio(n, total):
    return n/total if total else None


def pct(n, total):
    return f"{n/total:.2%}" if total else "—"


def table(title, cols, formats, rows):
    return Table("inquiry_overlap", title, cols.split(), rows, list(formats), [])


INPUT_RULES=("询盘底表每行是一个店铺当天的一个旺旺账号，对话和 CRM 任一来源出现都计入。"
             "按用户要求自行确定分析方法和输出表。跨店重复率按至少两店出现的账号数除以全部不同账号数，账号区分大小写。"
             "汇总中重复率用小数或百分数，分母为零留空。买家明细用独立的旺旺账号列，列出对应店铺与询盘日期。"
             "覆盖不完整就注明仅为已核样本，不宣称全期结果。")


class Report:
    def __init__(self, request, samples):
        self.request = request
        self.samples = sorted(samples, key=lambda x:(x.day,x.store))
        self.gaps = [s for s in self.samples if s.missing]
        self.stores = {name:set() for name in request.stores}
        self.visits = {}
        self.origins = {}
        for s in self.samples:
            for account in s.chats | s.crm:
                self.stores[s.store].add(account)
                self.visits.setdefault(account, {}).setdefault(s.store, []).append(s.day)
                sources=self.origins.setdefault((account,s.store),set())
                if account in s.chats:sources.add("对话")
                if account in s.crm:sources.add("CRM")
        self.shared = {k for k,v in self.visits.items() if len(v)>=2}
        self.total = len(self.visits)
        self.repeated = len(self.shared)
        self.all_stores = sum(len(v)==len(self.stores) for v in self.visits.values())

    def inputs(self):
        rows=[]
        coverage=[]
        for s in self.samples:
            coverage.append([s.store,s.day,len(s.chats|s.crm) if not s.missing or s.chats or s.crm else None,
                             s.missing+"不全" if s.missing else "已核对"])
            for values in s.details:
                rows.append([s.store,s.day,*values])
        return [table("询盘底表","店铺 日期 旺旺账号 首条消息 末条消息 买家消息 店铺回复 商品卡片ID CRM首次沟通日 来源 CRM最后询盘",
                      "sssss##ssss",rows),
                table("取数核对","店铺 日期 已核账号 核对状态","ss#s",coverage)]

    def instruction(self):
        return f"{self.request.period} 的授权询盘已批量读取，{len(self.gaps)} 个店铺日来源不全。"+INPUT_RULES

    def check(self,tables,question):
        """Reconcile the full result, independent of script, order or sheet titles."""
        from .agent_tasks import wants_detail
        from math import isclose
        def matches(value):
            if not self.total:return value in (None,"","—")
            try:
                raw=str(value).strip()
                rate=float(raw.rstrip("%％"))/(100 if raw.endswith(("%","％")) else 1)
                return isclose(rate,self.repeated/self.total,abs_tol=0.000051)
            except (TypeError,ValueError):return False
        if "率" in question:
            need(any(matches(row[i]) for t in tables for i,col in enumerate(t["columns"])
                     if "率" in col or "占比" in col for row in t["rows"]),
                 "没有找到与底表一致的整体重复率。请核对去重分母，输出单独的比例列。",422,"BATCH_INPUT")
        if not wants_detail(question):return None
        all_buyers=bool(re.search("全部买家|所有买家|全量买家",question))
        keys=set(self.visits) if all_buyers else self.shared
        candidates=[]
        for i,t in enumerate(tables):
            for j,label in enumerate(t["columns"]):
                if not re.search("旺旺|买家账号|买家ID|客户账号",label,re.I):continue
                if {row[j] for row in t["rows"]}!=keys:continue
                if keys and not any(re.search("店|日期|时间|来源",c) for c in t["columns"] if c!=label):continue
                candidates.append(i)
        need(candidates,"买家详情与底表不一致。请单独输出所需买家的旺旺账号及相关明细，核对每个账号，保留仅对话或仅 CRM 的买家。",422,"BATCH_INPUT")
        return candidates[0]

    def sources(self,account):
        items=[]
        for store in self.stores:
            origins=self.origins.get((account,store))
            if origins:
                name="对话和 CRM" if len(origins)==2 else "仅对话" if "对话" in origins else "仅 CRM"
                items.append(store+" · "+name)
        return "\n".join(items)

    def breakdown(self):
        for name, keys in self.stores.items():
            yield name, len(keys), len(keys & self.shared)

    def answer(self):
        n, total = self.repeated, self.total
        scope = "已核样本" if self.gaps else "全期"
        rows = [f"{self.request.period}，{len(self.stores)} 家店{scope}共 **{total}** 个不同旺旺账号。"
                if total else f"{self.request.period}，没有可核实的询盘账号，无法计算重复率。"]
        if total:
            rows.append(f"**{scope}跨店重复率 {pct(n,total)}**（{n} ÷ {total}）。"
                        f"{n} 个账号在至少两家店询盘，" +
                        (f"其中 {self.all_stores} 个在全部店铺询盘。" if len(self.stores)>2 else "每个账号只计一次。"))
        if self.gaps:
            rows.append(f"> {len(self.samples)} 个店铺日中有 {len(self.gaps)} 个来源不全，不能据此确定全期重复率。")
        if total:
            lines = ["| 店铺 | 店内去重 | 也在其他店询盘 | 占本店 |","| --- | ---: | ---: | ---: |"]
            for name,count,common in self.breakdown():
                if not count and any(item.store==name for item in self.gaps):
                    lines.append(f"| {name} | — | — | — |")
                else:
                    lines.append(f"| {name} | {count} | {common} | {pct(common,count)} |")
            rows.append("\n".join(lines))
            rows.append("对话或 CRM 任一来源出现就计入。同一旺旺账号在同店多天只算一次，在两家及以上店铺出现算一位跨店买家。")
        return "\n\n".join(rows)

    def sheets(self):
        n, total = self.repeated, self.total
        status = "仅已核样本" if self.gaps else "来源已核对"
        totals = [[self.request.period, total or (None if self.gaps else 0), n if total or not self.gaps else None,
                   ratio(n,total), self.all_stores if total or not self.gaps else None, len(self.gaps), status]]
        unknown = {s.store for s in self.gaps if not self.stores[s.store]}
        by_shop = [[k,None,None,None,None] if k in unknown else [k,t,r,ratio(r,t),t-r]
                   for k,t,r in self.breakdown()]
        pairs = []
        for (a,x),(b,y) in combinations(self.stores.items(),2):
            if a in unknown or b in unknown:
                pairs.append([a,b,None,None,None,None,None])
                continue
            both = len(x & y)
            pairs.append([a,b,both,len(x|y),ratio(both,len(x|y)),ratio(both,len(x)),ratio(both,len(y))])
        details = [[k,len(v),*["\n".join(v.get(s,[])) for s in self.stores]]
                   for k,v in sorted(self.visits.items(),key=lambda x:(-len(x[1]),x[0]))]
        daily = [[s.day,s.store,len(s.chats) if s.chat_ok or s.chats else None,
                  len(s.crm) if s.crm_ok or s.crm else None,len(s.chats|s.crm) if not s.missing or s.chats or s.crm else None,
                  s.missing+"不全" if s.missing else "已核对"] for s in self.samples]
        notes = [["询盘天数","同一旺旺账号在同一天向多家店铺询盘，跨店去重天数只记一天。首次和末次均指统计期内已核日期。"],
                 ["整体重复率","至少两家店有询盘的不同账号数 ÷ 全部店铺询盘账号并集。同一账号跨三店也只算一次。"],
                 ["分店占比","本店也在其他店询盘的账号数 ÷ 本店去重账号数。各店人数不能相加。"],
                 ["两店重合率","两店共有账号数 ÷ 两店账号并集。多店共有账号会出现在多个组合，不能相加。"],
                 ["数据来源","对话和 CRM 任一来源出现即计入。仅对话也包括已核实询盘账号但聊天文本不完整的记录。仅某一方返回不代表另一方没有记录。账号保留大小写，不按姓名或电话合并。"],
                 ["数据覆盖","缺失来源见取数核对。来源不全时，所有统计仅指已核样本，不代表完整期间。分母为零不填比例。"]]
        head = ["旺旺账号","询盘店数",*[s+" · 询盘日期" for s in self.stores],"各店来源"]
        for row in details:row.append(self.sources(row[0]))
        formats = ["s","#"]+["s"]*(len(self.stores)+1)
        repeated=[]
        for account, count, *_ in details:
            if count<2:continue
            visits=self.visits[account]
            days=sorted({d for group in visits.values() for d in group})
            cells=[]
            for name in self.stores:
                dates=sorted(set(visits.get(name,())))
                cells.extend(["\n".join(dates) or None,len(dates)])
            repeated.append([account,count,*cells,days[0],days[-1],"是" if count==len(self.stores) else "否",len(days),self.sources(account)])
        buyer_columns=["旺旺账号","询盘店数",*[s+" · "+label for s in self.stores for label in ("询盘日期","询盘天数")],
                       "首次询盘日","末次询盘日","是否全店共有","询盘天数（跨店去重）","各店来源"]
        buyer_formats=list("s#"+"s#"*len(self.stores)+"sss#s")
        return [
            table("跨店询盘重复率","日期范围 去重账号 跨店账号 重复率 全店共有 来源不全店日 覆盖情况","s##%##s",totals),
            table("各店重复率","店铺 店内去重 跨店账号 占本店 仅本店","s##%#",by_shop),
            table("两店交集","店铺甲 店铺乙 共有账号 去重账号 两店重合率 占甲店 占乙店","ss##%%%",pairs),
            Table("inquiry_overlap","跨店买家",buyer_columns,repeated,buyer_formats,[]),
            Table("inquiry_overlap","全部买家",head,details,formats,[]),
            table("取数核对","日期 店铺 对话账号 CRM账号 当日去重 核对状态","ss###s",daily),
            table("计算口径","指标 说明","ss",notes)]

def save_report(turn, report):
    incomplete = " · 已核样本" if report.gaps else ""
    period = report.request.period
    payload = excel.workbook(report.sheets(), period+incomplete, trial=False, focus=turn.batch.focus)
    with db.Session() as session:
        u = turn.verify(session)
        need({shop_agent.DETAIL,"create_workbook"} <= turn.allowed & ai_access.allowed_tools(u),
             "当前账号没有导出询盘明细的权限。",403,"FORBIDDEN")
        return artifacts.save(u, "跨店询盘重复率 "+period+incomplete+".xlsx", payload)


async def execute(ctx, emit):
    from . import chat
    turn, log, request = ctx.turn, ctx.log, ctx.overlap

    def begin(name, title, args):
        turn.attempts += 1
        job = chat.Query(name,args,title,"",args=args)
        frame = log.begin(title,request.period,name,inspect=turn.archive.key)
        job.step = log.steps[-1]
        turn.archive.capture(job,"running")
        emit(frame)
        return job

    def finish(job, data, summary):
        job.data = data
        turn.archive.capture(job,"done")
        ctx.executed.append(job.name)
        emit(log.finish(summary,step=job.step))

    lock=asyncio.Lock()
    async def read_store(store):
        args = dict(store=store,start=str(request.start),end=str(request.end))
        job = begin(shop_agent.DETAIL,"按天核对"+store.removeprefix("1688")+"询盘账号",args)
        async with query_runtime.slot(turn.actor,turn.concurrency,True):
            link = await anyio.to_thread.run_sync(sa.authorized,store,False)
        samples = []
        for i in range(request.days):
            stamp = str(request.start+timedelta(days=i))
            sample=ctx.samples.get((store,stamp))
            if sample is None:
                async with query_runtime.slot(turn.actor,turn.concurrency,True):
                    sample = await anyio.to_thread.run_sync(read_day,turn,store,link,stamp)
                async with lock:
                    ctx.samples[store,stamp]=sample
                    if len(ctx.samples)%10==0:
                        from . import task_journal
                        await anyio.to_thread.run_sync(task_journal.checkpoint,ctx)
            samples.append(sample)
            job.step["summary"] = f"{stamp} · {i+1}/{request.days} 天"
            emit(chat.event("step",step=job.step))
        await anyio.to_thread.run_sync(turn.checkpoint)
        keys = set().union(*(s.chats | s.crm for s in samples))
        missing = sum(bool(s.missing) for s in samples)
        rows = [[s.day,len(s.chats|s.crm) if not s.missing or s.chats or s.crm else None,
                 s.missing+"不全" if s.missing else "已核对"] for s in samples]
        data = dict(store=store,action="inquiry_overlap",title="询盘账号核对",window=request.period,
                    columns=["日期","已核账号","来源"],formats=["s","#","s"],rows=rows,total=len(rows))
        finish(job,data,f"{len(samples)} 天 · 已核 {len(keys)} 个账号"+(f" · {missing} 天来源不全" if missing else ""))
        return samples

    tasks = [asyncio.create_task(read_store(s)) for s in request.stores]
    try:
        groups = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    await anyio.to_thread.run_sync(turn.checkpoint)
    emit(log.begin("合并对话和 CRM 询盘记录",purpose="逐店核对日期与账号，保留单一来源的买家。"))
    report = Report(request,[sample for group in groups for sample in group])
    emit(log.finish(f"{len(report.samples)} 个店铺日 · {len(report.gaps)} 个来源不全"))
    from .shop_batch import dataset
    turn.batch.audit=report
    turn.batch.inputs=[dataset(t) for t in report.inputs()]
    turn.batch.tables=turn.batch.inputs
    turn.batch.tools.add(shop_agent.DETAIL)
    turn.scope_state.dates.append(dict(start=str(request.start),end=str(request.end)))
    turn.batch.warnings.update(x.store+" "+x.day for x in report.gaps)
    for store in report.stores:
        sellers={key for s in report.samples if s.store==store for key in s.sellers}
        if len(sellers)==1:turn.batch.ids[store]=sellers.pop()
    return report


async def standard(ctx, emit, report):
    """Preserve the verified read-only report for members without script permission."""
    from . import chat
    from .shop_batch import dataset
    turn,log,request=ctx.turn,ctx.log,report.request
    turn.batch.tables=[dataset(t) for t in report.sheets()]
    turn.batch.focus=3 if report.repeated else 0
    text=report.answer()
    if request.export:
        if "create_workbook" not in turn.allowed:
            return text+"\n\n当前账号或技能未开放 Excel 导出，未生成文件。"
        turn.attempts+=1
        job=chat.Query("create_workbook",{},"生成询盘报表","",args=dict(title="跨店询盘重复率"))
        emit(log.begin(job.title,request.period,job.name,inspect=turn.archive.key))
        job.step=log.steps[-1]
        turn.archive.capture(job,"running")
        try:
            item = await anyio.to_thread.run_sync(save_report,turn,report)
        except Rule as exc:
            if exc.status in (401,403,409):raise
            turn.archive.capture(job,"error",exc.message)
            emit(log.finish(exc.message,True,step=job.step))
            return text+"\n\nExcel 未生成。"+exc.message
        job.data=item
        turn.archive.capture(job,"done")
        ctx.executed.append(job.name)
        emit(log.finish(item["name"],step=job.step))
        turn.batch.exported=True
        turn.evidence.sources.append(dict(title=item["name"],file_id=item["id"],file_kind="xlsx",
                                          tool=job.name,month=str(request.start)[:7]))
    return text
