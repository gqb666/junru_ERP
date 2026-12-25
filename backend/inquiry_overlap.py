"""Authorized daily inquiry inputs and an independent reconciliation for cross-store reports."""
import asyncio
import re
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import combinations

import anyio

from . import (ai_access, commerce, db, merchant_inquiries as mi,
               query_runtime, shop_agent, store_analytics as sa, tool_recovery)
from .core import Rule, need
from .grids import Table


@dataclass(frozen=True)
class Request:
    stores: tuple
    start: date
    end: date
    export: bool
    view: str = "overlap"
    buyers: str = "none"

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


def parameters(stores):
    """Structured, model-selected source. No inference from the question."""
    return dict(
        type="object", additionalProperties=False, required=["stores", "start", "end", "view"],
        properties=dict(
            stores=dict(type="array", minItems=1, uniqueItems=True,
                        items=dict(type="string", enum=list(stores))),
            start=dict(type="string", format="date"),
            end=dict(type="string", format="date"),
            view=dict(type="string", enum=["rows", "overlap"],
                      description="rows 提供逐店逐日账号底表及覆盖范围。overlap 额外按旺旺账号对比跨店重复率。"),
            buyers=dict(type="string", enum=["none", "shared", "all"],
                        description="核对跨店结果中的指定买家明细。shared 跨店买家，all 所有买家。"),
        ),
        description=("从对话与 CRM 并集批量提取询盘账号，不含聊天原文。提供 code 时直接处理底表；"
                     "也可先看结果，再用 source=inputs 自写脚本处理，source=current 复用本轮成表。")
    )


def request(turn, options, export, today):
    need((turn.shop or getattr(turn,"full_access",False)) and shop_agent.DETAIL in turn.allowed, "当前没有询盘明细权限。", 403, "FORBIDDEN")
    stores = tuple(options["stores"])
    need(stores and set(stores) <= set(turn.shop_names), "店铺不可用。", 403, "FORBIDDEN")
    start, end = (date.fromisoformat(options[k]) for k in ("start", "end"))
    need(start <= end <= today, "请核对起止日期，结束日不能晚于今天。", 422, "BATCH_INPUT")
    view = options["view"]
    buyers = options.get("buyers", "none")
    need(view != "overlap" or len(stores) >= 2, "比较跨店询盘需要至少两家店铺。", 422, "BATCH_INPUT")
    need(view == "overlap" or buyers == "none", "跨店明细核对请使用 view=overlap。", 422, "BATCH_INPUT")
    return Request(stores, start, end, bool(export), view, buyers)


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

    def check(self,tables):
        """Reconcile the full result, independent of script, order or sheet titles."""
        if self.request.view != "overlap":return None
        from math import isclose
        def matches(value):
            if not self.total:return value in (None,"","—")
            try:
                raw=str(value).strip()
                rate=float(raw.rstrip("%％"))/(100 if raw.endswith(("%","％")) else 1)
                return isclose(rate,self.repeated/self.total,abs_tol=0.000051)
            except (TypeError,ValueError):return False
        if self.total:
            need(any(matches(row[i]) for t in tables for i,col in enumerate(t["columns"])
                     if "率" in col or "占比" in col for row in t["rows"]),
                 "没有找到与底表一致的整体重复率。请核对去重分母，输出单独的比例列。",422,"BATCH_INPUT")
        if self.request.buyers=="none":return None
        keys=set(self.visits) if self.request.buyers=="all" else self.shared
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

async def collect(turn, spec, progress, context=None):
    """Fetch only the store-days explicitly selected. Resume completed reads."""
    from . import task_journal

    batch = turn.batch
    cache = batch.samples
    batch.request = spec
    batch.audit = None
    lock = asyncio.Lock()
    completed = 0
    total = len(spec.stores) * spec.days
    reads = 0

    async def read_store(store):
        nonlocal completed, reads
        rows = []
        link = None
        for i in range(spec.days):
            stamp = str(spec.start + timedelta(days=i))
            key = (store, stamp)
            if key not in cache:
                async with query_runtime.slot(turn.actor, turn.concurrency, True):
                    await anyio.to_thread.run_sync(turn.checkpoint)
                    if link is None:
                        link = await anyio.to_thread.run_sync(sa.authorized, store, False)
                    row = await anyio.to_thread.run_sync(read_day, turn, store, link, stamp)
                async with lock:
                    cache[key] = row
                    reads += 1
                    if context and reads % 10 == 0 and not spec.export:
                        await anyio.to_thread.run_sync(task_journal.checkpoint, context)
            rows.append(cache[key])
            completed += 1
            progress(f"{store} · {stamp} · 已核 {completed}/{total} 个店铺日")
        return rows

    with db.Session() as session:
        user = turn.verify(session)
        need(shop_agent.DETAIL in ai_access.allowed_tools(user), "询盘明细权限已变化。", 403, "FORBIDDEN")
    tasks = [asyncio.create_task(read_store(store)) for store in spec.stores]
    try:
        groups = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    await anyio.to_thread.run_sync(turn.checkpoint)
    report = Report(spec, [row for group in groups for row in group])
    batch.audit = report
    batch.calculated = False
    batch.tools.add(shop_agent.DETAIL)
    turn.scope_state.dates.append(dict(start=str(spec.start), end=str(spec.end)))
    batch.warnings = {x.store + " " + x.day for x in report.gaps}
    for store in spec.stores:
        sellers = {key for row in report.samples if row.store == store for key in row.sellers}
        if len(sellers) == 1:
            batch.ids[store] = sellers.pop()
    return report, reads
