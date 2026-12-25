
"""Validated conversational state. The remote model chooses the tools and their arguments.

Only previously authorised, resolved identities may survive a turn. Never turn an
ambiguous subject into a whole-company query or transmit internal record IDs.
"""
from dataclasses import dataclass, field
from datetime import date,timedelta
from agent.merchant import INQUIRY_TOOLS,PLAN_TOOLS
import re
from agent.toolkit import TOOLS,check
from agent.extended_schemas import EXTRA,REPORTS,FILES,SHOP
from .core import Rule,need,txt,ORDER_CHANNELS,day
from .tool_scope import compact,interval

FIELDS={"customer":"customer_id","seller":"seller_id","order":"order_id"}
INPUTS={"customer":"customer","seller":"seller","external_no":"order"}
KINDS={"customer":"客户","seller":"销售","order":"合同"}
HIDDEN={"order_id","seller_id","customer_id","payment_id","inquiry_id"}
PAGE=10
MAX_CHOICES=8
TEMPORAL={"month","start","end"}
WHO={"subject","candidate","scope","scope_quote"}


def same_store(a,b):
    return (isinstance(a,str) and isinstance(b,str) and bool(a) and bool(b)
            and a.removeprefix("1688")==b.removeprefix("1688"))


def tool_definitions(allowed,*,catalog=TOOLS):
    """Model-specific compact schema. The actual MCP checks its full schema again."""
    out=[]
    for name in sorted(allowed):
        tool=catalog[name]
        src=tool["inputSchema"]["properties"]
        props={}
        for k,v in src.items():
            if k in HIDDEN or k in ("file_id","inquiry_file_id"):continue
            if v.get("type") in ("array","object"):
                props[k]=v
                continue
            if "enum" in v:
                props[k]=dict(type=v.get("type","string"),enum=v["enum"])
                if v.get("description"):props[k]["description"]=v["description"]
            elif k=="month":props[k]=dict(type="string",description="YYYY-MM，省略则沿用上下文月份")
            elif k in ("start","end"):props[k]=dict(type="string",description="YYYY-MM-DD")
            elif k=="limit" and name in PLAN_TOOLS:
                props[k]=dict(type="integer",minimum=1,maximum=v["maximum"],
                              description=f'默认按最大页 {v["maximum"]} 行查。只在 more 为真时用 next_offset 翻页。')
            elif k=="limit" and name in INQUIRY_TOOLS and "view" in src:
                props[k]=dict(type="integer",minimum=1,maximum=v["maximum"],
                              description=f'聊天原文每页最多 {v["maximum"]} 段，买家明细每页最多 {PAGE} 位。')
            elif k=="limit":props[k]=dict(type="integer",minimum=1,maximum=PAGE)
            else:props[k]={a:b for a,b in v.items() if a in ("type","minimum","maximum","maxLength","description")}
        if name!="find_subjects" and (name not in EXTRA or "dataset" in src):
            if any(k in src for k in FIELDS.values()):
                props["subject"]=dict(type="string",description="用户提到的姓名或客户名。身份不确定时使用本字段，不要猜是销售还是客户。")
                props["candidate"]=dict(type="integer",minimum=1,maximum=MAX_CHOICES,description="对方明确选择的上轮同名候选序号")
            props["scope"]=dict(type="string",enum=["continue","new","all"],
                description="默认 continue 沿用对象，new 更换对象，all 明确要求解除对象限制时使用")
            props["scope_quote"]=dict(type="string",description="使用 all 时，逐字引用用户本轮明确要求改查整体的短语")
        # Display text is consumed by chat, never passed to the MCP server.
        props["progress"]=dict(type="string",maxLength=28,
            description="可选。给用户看的简短操作提示，例如「核对签约日和回款」。只写本次操作，不含推理、姓名、金额或参数。")
        schema=dict(type="object",properties=props,additionalProperties=False)
        if name=="list_orders":schema["required"]=["date_basis"]
        if name in EXTRA:schema["required"]=[k for k in tool["inputSchema"].get("required",[]) if k in props]
        out.append(dict(type="function",function=dict(name=name,description=tool["description"],parameters=schema)))
    return out


def short_record(r):
    return {k:r[k] for k in ("kind","id","label","detail")}


def defined_targets(prior):
    values=prior.get("subjects") or ([prior["target"]] if prior.get("target") else [])
    return {t["kind"]:t for t in values if isinstance(t,dict) and t.get("kind") in FIELDS}


def date_args(previous,base):
    spans=previous.get("periods",[])
    if spans:
        last=spans[-1]
        if last and set(last)<=TEMPORAL:return last
    return {"month":previous.get("month") or base}


@dataclass
class ConversationScope:
    text:str
    month:str
    previous:dict
    targets:dict=field(default_factory=dict)
    choices:list=field(default_factory=list)
    dates:list=field(default_factory=list)
    calls:list=field(default_factory=list)
    blocked:bool=False
    resolved:bool=False
    aliases:dict=field(default_factory=dict)

    def __post_init__(self):
        self.targets=defined_targets(self.previous)
        self.choices=self.previous.get("pending",[])[:MAX_CHOICES]
        # ``unresolved`` without pending candidates carries no question the
        # user can answer (for example a search that returned zero rows, or a
        # legacy checkpoint). It must not make every later recap unrecoverable.
        self.blocked=bool(self.previous.get("unresolved") and self.choices)

    @property
    def target(self):
        return next((self.targets[k] for k in ("order","customer","seller") if k in self.targets),None)

    def state(self):
        dates=self.dates or [date_args(self.previous,self.month)]
        last=dates[-1]
        month=last.get("month") or last.get("end",self.month)[:7]
        calls=self.calls or self.previous.get("calls",[])
        return dict(subjects=list(self.targets.values()),pending=self.choices,
                    periods=dates,month=month,unresolved=self.blocked,calls=calls[-8:])

    def hint(self):
        # No internal UUID, free-text notes, contact information or raw history.
        prev=self.previous
        prior=[{k:v for k,v in args.items() if k in ("channel","category","product","online","group_by","status",
               "kind","offset","limit","payment_status","stage","bucket","assigned","converted","review","date_basis","entry_scope")}|
               {"tool":name} | ({k:v for k,v in args.items() if k in ("store","stores","days","date","start","end","plan","solution","solution_id","keyword","item","device","tag","dimension")} if name in SHOP else {}) for name,args in prev.get("calls",[])[-4:]]
        return dict(periods=prev.get("periods") or [date_args(prev,self.month)],last_rows=prev.get("rows",[]),
                    subjects=[KINDS[k] for k in defined_targets(prev)],last_queries=prior,
                    pending=[{"candidate":i,"kind":KINDS[r["kind"]],"matches_reply":self.matches_detail(r)}
                             for i,r in enumerate(self.choices,1)],
                    unresolved=self.blocked)

    def matches_detail(self,row):
        reply=compact(self.text)
        return any(len(compact(word))>=2 and compact(word) in reply
                   for word in [*row.get("detail","").split("·")[1:],row["id"][-6:]])

    def bind_search(self,items,total):
        """Keep the result of an explicit MCP search in the conversation."""
        self.choices=items[:MAX_CHOICES]
        self.blocked=len(items)!=1 or total!=1
        if not self.blocked:
            self.targets={items[0]["kind"]:short_record(items[0])}
            self.choices=[]
            self.resolved=True
        else:
            self.targets={}

    def _mention_check(self,directory,subjects,params):
        # Check a literal, visible entity against the model's proposed scope.
        # This is a veto only; it never picks a tool, adds a guessed name or runs a query.
        q=compact(self.text)
        if params.get("payer") or params.get("account") or params.get("number"):return
        mentions={k for k in directory.aliases if len(k)>=2 and k in q and k not in ORDER_CHANNELS
                  and k not in directory.teams and not k.isdecimal()}
        mentions=[x for x in mentions if not any(x!=y and x in y for y in mentions)]
        for alias in mentions:
            if any(alias in compact(row.get("detail","")) and row in self.choices for row in subjects.values()):continue
            candidates=directory.aliases[alias]
            need(any((s["kind"],s["id"]) in candidates for s in subjects.values()),
                "问题中的对象没有被正确限定，请使用该对象重新发起查询，不能返回整体数据。",422,"SCOPE_MISMATCH")

    def _candidate(self,directory,value,kind):
        value=txt(value,"查询对象",140)
        if value in self.aliases:
            ref=self.aliases[value]
            resolved={"合同":"order","客户":"customer","销售":"seller"}.get(ref["type"])
            key=ref.get("key")
            bound=self.targets.get(resolved)
            if not key and bound and not self.choices and not self.blocked and bound["label"]==ref["label"]:
                # Old aliases didn't always store a key. Only reuse an already
                # bound identity of the same kind; never guess from a name.
                key=bound["id"]
            if not (resolved and (not kind or kind==resolved) and key):
                if self.resolved and len(self.targets)==1 and not self.choices and not self.blocked:
                    raise Rule("对象已唯一确定，请省略对象字段，沿用已匹配的对象。",422,"ALIAS_MISMATCH")
                raise Rule("请说明具体的合同或客户。")
            need(not self.choices,
                 "同名对象尚未确认，请先说明跟进人或序号。",422,"SCOPE_MISMATCH")
            row=directory.get(resolved,key)
            need(row["label"]==ref["label"],"原记录已变化，请重新核对。")
            return row
        pending=[r for r in self.choices if (not kind or kind==r["kind"]) and compact(value)==compact(r["label"])]
        same=[r for r in self.targets.values() if (not kind or kind==r["kind"]) and compact(value)==compact(r["label"])]
        if same and not pending and len(same)==1:return directory.get(same[0]["kind"],same[0]["id"])
        need(compact(value) in compact(self.text) or pending,"请使用本轮提到的对象或沿用上轮对象。",422,"SCOPE_MISMATCH")
        matches=directory.search(value,kind,partial=True)
        if not matches:
            self.blocked=True
            raise Rule("当前权限内没有匹配记录，请核对姓名、客户名或合同号。",404,"NOT_FOUND")
        if len(matches)>1:
            self.choices=[short_record(x) for x in matches[:MAX_CHOICES]]
            self.blocked=True
            raise Rule("有多条同名记录，请用一句话请用户说明对应的跟进人或序号。",409,"AMBIGUOUS")
        return matches[0]

    def _check_calendar(self,when):
        """Check proposed dates for a literal month or an unqualified current year."""
        text=compact(self.text)
        if "今年" in text and not re.search(r"[月周季日号比至从]|半年|同期|上年|去年|前年|最近|[一二三四五六七八九十\d]+天",text):
            today=day()
            year=today[:4]
            need(when.get("start")==year+"-01-01" and when.get("end") in (today,year+"-12-31"),
                 f"请按今年的完整区间查询，start 为 {year}-01-01，end 为 {today}，不传 month。",422,"CALENDAR_MISMATCH")
        matches=list(re.finditer(r"(?<!\d)(?:(19\d{2}|20\d{2}|21\d{2})年)?(1[0-2]|0?[1-9])月",text))
        if len(matches)!=1:return
        year,mo=matches[0].groups()
        month=when.get("month") or when.get("end","")[:7]
        if not month:return
        if month[5:7]==mo.zfill(2) and (not year or month[:4]==year):return
        if "比较" in text or "比" in text or "上月" in text or "同期" in text:return
        raise Rule("工具日期与本轮指定月份不一致，请核对用户明确说出的月份后重试。",422,"CALENDAR_MISMATCH")

    def buyer_page(self,name,args):
        # Only the most recent page seen in this conversation, store and day.
        for tool,prev in reversed(self.previous.get("calls",[])+self.calls):
            if (tool==name and "buyer_ids" in prev and prev.get("date")==args.get("date")
                    and same_store(prev.get("store"),args.get("store"))):
                return prev["buyer_ids"]
        return []

    def resolve(self,name,raw,directory,*,catalog=TOOLS):
        need(isinstance(raw,dict),"参数应为对象")
        props=catalog[name]["inputSchema"]["properties"]
        allowed=(set(props)-HIDDEN)|WHO
        need(set(raw)<=allowed,"该工具不支持指定字段，请检查工具定义。")
        f={k:v for k,v in raw.items() if k not in WHO and v is not None and v!=""}
        if name in INQUIRY_TOOLS:
            need(not ({"buyer_id","buyer_index"}&(raw.keys()-f.keys())),"请核对指定买家，不能使用空值。")
            if {"buyer_id","buyer_index"}&f.keys():
                need(f.get("view","messages")=="messages","指定买家时请选择聊天记录。")
                f["view"]="messages"
        if isinstance(f.get("number"),str) and f["number"] in self.aliases:
            ref=self.aliases[f["number"]]
            need(ref["type"]=="流水" and ref.get("key"),"流水引用不正确。")
            f.pop("number")
            f["payment_id"]=ref["key"]
        mode=raw.get("scope","continue")
        need(mode in ("continue","new","all"),"查询范围无效")
        if self.blocked and not self.choices:self.blocked=False
        if name=="list_orders":
            # Older compatible providers may omit a required enum on a follow-up.
            # Keep the last confirmed choice in this conversation only.
            prior=self.calls or self.previous.get("calls",[])
            literal=compact(self.text)
            explicit_entry=any(w in literal for w in ("录单","录入的订单","登记的订单")) and not any(
                    w in literal for w in ("签约","签订","对比","比较"))
            if explicit_entry:
                # A legacy call can omit the new enum. Preserve the user's
                # explicit date basis only on this already model-selected tool.
                f.setdefault("date_basis","entered")
                need(f.get("date_basis")=="entered",
                     "用户问首次录单，请用 date_basis=entered 重新查询，一次覆盖所有审核状态。",422,"BASIS_MISMATCH")
            elif mode=="continue" and prior and prior[-1][0]==name and "date_basis" not in f and not any(
                    w in literal for w in ("签约","签订","新签")):
                for k in ("date_basis","entry_scope"):
                    if k in prior[-1][1]:f.setdefault(k,prior[-1][1][k])
        # Only the private shop catalog supports transcripts. A follow-up
        # may inherit view=messages, so determine its page size after binding.
        shop_detail=name in INQUIRY_TOOLS and "view" in props
        if name in PLAN_TOOLS:f.setdefault("limit",props["limit"]["maximum"])
        if "limit" in f:
            need(type(f["limit"]) is int and f["limit"]>0,"每页条数有误")
            if name in PLAN_TOOLS:f["limit"]=min(f["limit"],props["limit"]["maximum"])
            elif not shop_detail:f["limit"]=min(f["limit"],PAGE)
        if "store" in f and isinstance(f["store"],str) and f["store"] in self.aliases:
            store=self.aliases[f["store"]]
            need(store["type"]=="店铺","请选择店铺")
            f["store"]=store["label"]
        if "month" in props and not (name=="create_workbook" and "worksheets" in f):
            when={k:v for k,v in f.items() if k in TEMPORAL}
            via_alias=any(isinstance(raw.get(k),str) and raw[k] in self.aliases for k in ("external_no","subject"))
            if not when and (name not in ("get_order","get_payment","search_customers") or name=="get_order" and via_alias):
                when=(self.dates[-1] if self.dates else date_args(self.previous,self.month))
                if "start" not in props and not raw.get("month") and when.get("end"):when={"month":when["end"][:7]}
                if set(when)=={"end"} and name!="receivables":when={"month":when["end"][:7]}
                f.update(when)
            if when:
                interval(when)
                if name=="list_orders" and f.get("date_basis")=="entered" and "今天" in literal and not any(
                        w in literal for w in ("截至","截止","至今","到今","之前","昨天","比","以来","最近","本周","本月")):
                    today=day()
                    need(f.get("start")==today==f.get("end") and not f.get("month"),
                         f"今天按北京时间 {today} 核对，start 与 end 均需为这一天，不传 month。",422,"CALENDAR_MISMATCH")
                self._check_calendar(when)
                if when not in self.dates:self.dates.append(when)
        if name in EXTRA and not f.get("dataset"):
            # The selected tool performs its own table and file permission checks.
            if name not in FILES and "store" in props and "store" not in f and mode=="continue":
                last=next((a.get("store") for n,a in reversed(self.calls or self.previous.get("calls",[])) if (n in SHOP or n in REPORTS or n=="read_accio_tool" or n.startswith("accio_")) and a.get("store")),None)
                if last:f["store"]=last
            if name in SHOP and mode=="continue":
                history=self.previous.get("calls",[])+self.calls
                last=next((v for t,v in reversed(history) if t in SHOP and t!="list_1688_stores"),{})
                if "start" in props and not ({"start","end"}&set(f)) and last.get("start") and last.get("end"):
                    f.update(start=last["start"],end=last["end"])
                if "date" in props and "date" not in f and last.get("date"):f["date"]=last["date"]
                if name in INQUIRY_TOOLS:
                    # A per-store follow-up can follow a single-store comparison.
                    if "store" in props and not raw.get("store") and len(last.get("stores",[]))==1:f["store"]=last["stores"][0]
                    if not f.get("date"):
                        if last.get("start") and last["start"]==last.get("end"):f["date"]=last["start"]
                        elif not last:
                            days={v["start"] for v in self.previous.get("periods",[]) if v.get("start") and v.get("start")==v.get("end")}
                            f["date"]=next(iter(days)) if len(days)==1 else str(date.fromisoformat(day())-timedelta(days=1))
                    if "buyer_index" in f and not raw.get("store"):
                        stores={v["store"].removeprefix("1688") for t,v in (self.calls or self.previous.get("calls",[]))
                                if t==name and v.get("buyer_ids") and v.get("date")==f.get("date")}
                        need(len(stores)<=1,"有多家店铺的买家表，请先说明要查哪家。")
                same_page=(f.get("offset") and same_store(f.get("store"),last.get("store"))
                           and f.get("date")==last.get("date") and history[-1][0]==name)
                if (name in INQUIRY_TOOLS and f.get("offset") and last.get("buyer_id")
                        and f.get("view","messages")=="messages" and not {"buyer_id","buyer_index"}&f.keys()):
                    need(same_page,"翻看同一买家的消息时，请核对店铺、日期和旺旺账号。")
                    f.update(view="messages",buyer_id=last["buyer_id"])
                if same_page and f.get("view",last.get("view"))==last.get("view"):
                    for k,v in last.items():
                        if k=="buyer_id" and "buyer_index" in f:continue
                        if k in props and k not in ("offset","limit"):f.setdefault(k,v)
            if name in INQUIRY_TOOLS and f.get("date"):
                # Check an explicit day only after model tool selection.
                exact=re.findall(r"(?<!\d)(20\d\d)[./年-](\d{1,2})[./月-](\d{1,2})(?!\d)",self.text)
                if len(exact)==1 and not any(w in self.text for w in ("对比","同期","前一天","后一天","至","之间","以来","起","比较")):
                    y,m,d=exact[0]
                    expected=f"{y}-{int(m):02}-{int(d):02}"
                    need(f["date"]==expected,f"用户指定的询盘统计日是 {expected}，请核对后重试。",422,"CALENDAR_MISMATCH")
                when=dict(start=f["date"],end=f["date"])
                interval(when)
                self._check_calendar(when)
                if when not in self.dates:self.dates.append(when)
            if "buyer_index" in f:
                number=f.pop("buyer_index")
                need(type(number) is int and not f.get("buyer_id"),"买家行号与旺旺账号只能选一个。")
                store=f.get("store")
                need(isinstance(store,str),"请先选择买家所在店铺。")
                page=self.buyer_page(name,f)
                need(1<=number<=len(page),"请先核对该店当天的买家明细和行号。")
                f["buyer_id"]=page[number-1]
            if shop_detail:
                if "buyer_id" in f:
                    from .wangwang import account
                    f["buyer_id"]=account(f["buyer_id"])
                    need(f["buyer_id"],"请使用完整的旺旺账号。")
                maximum=props["limit"]["maximum"] if f.get("view")=="messages" else PAGE
                f["limit"]=min(f.get("limit",maximum),maximum)
            check(name,f,catalog=catalog)
            return f
        if name in REPORTS and "store" in props and not f.get("store") and mode=="continue" and not raw.get("seller"):
            previous=self.calls or self.previous.get("calls",[])
            if previous and previous[-1][0] in REPORTS and previous[-1][1].get("store"):
                f["store"]=previous[-1][1]["store"]
        if name=="find_subjects":
            f["limit"]=PAGE
            need("query" in f and compact(f["query"]) in compact(self.text),"请使用用户提供的关键词")
            check(name,f)
            return f
        if name=="search_customers" and "query" in f:
            need(compact(f["query"]) in compact(self.text) or any(a.get("query")==f["query"] for _,a in self.previous.get("calls",[])),
                 "请提供本次要搜索的客户名称")
        selected={}
        if "candidate" in raw:
            idx=raw["candidate"]
            pending=self.choices or (list(self.targets.values()) if self.resolved and len(self.targets)==1 else [])
            need(type(idx)is int and 1<=idx<=len(pending) and (len(pending)==1 or self.previous.get("pending")),
                 "请先向用户确认同名对象。",422,"SCOPE_MISMATCH")
            row=pending[idx-1]
            explicit=[i for i in pending if self.matches_detail(i)]
            need(len(explicit)!=1 or row==explicit[0],"回复中的负责人和所选对象不一致，请再确认。")
            selected[row["kind"]]=directory.get(row["kind"],row["id"])
        for field,kind in [("subject",""),*INPUTS.items()]:
            value=raw.get(field)
            if not value:continue
            if field in f:f.pop(field)
            if "candidate" in raw:
                need(any((not kind or k==kind) and compact(r["label"])==compact(value) for k,r in selected.items()),
                     "选定的记录与名称不一致。")
                continue
            r=self._candidate(directory,value,kind)
            need(r["kind"] not in selected or selected[r["kind"]]["id"]==r["id"],"一次只能限定一个同类对象")
            selected[r["kind"]]=r
        if mode=="all":
            quote=compact(raw.get("scope_quote"))
            if self.targets or self.blocked or self.choices:
                need(len(quote)>=2 and quote in compact(self.text) and not self.resolved,
                     "无法解除原对象限制，请确认是否要查整体数据。",422,"SCOPE_MISMATCH")
            need(not selected,"整体范围与指定对象冲突")
            bound={}
        elif selected:
            if self.resolved and self.targets and not all(k in self.targets and self.targets[k]["id"]==v["id"] for k,v in selected.items()):
                need(mode=="new","同一轮补查不能更换查询对象。")
            bound=selected
        elif name=="search_customers" and f.get("query"):
            bound={}
        elif mode=="new" and not self.targets and not self.choices:
            # No subject was bound, so there is nothing to replace. An
            # explicit new scope can clear stale recap state for an aggregate
            # report such as inquiry_summary.
            bound={}
        else:
            need(mode!="new","更换对象时请填写新的名称。",422,"SCOPE_MISMATCH")
            need(not self.choices and not self.blocked,"请先确认上轮查询对象。",422,"SCOPE_MISMATCH")
            bound=self.targets
        if not (name=="search_customers" and f.get("query")):
            self._mention_check(directory,bound,f)
        for kind,row in bound.items():
            live=directory.get(kind,row["id"])
            field=FIELDS[kind]
            need(field in props,"此工具不支持当前对象，不能扩大查询范围。",422,"SCOPE_MISMATCH")
            f[field]=live["id"]
        check(name,f)
        self.targets={k:short_record(r) for k,r in bound.items()}
        self.choices=[]
        self.blocked=False
        self.resolved=True
        return f
