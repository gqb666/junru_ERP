"""Scope validation shared by business chat and external MCP. Always resolve against visible data."""
from collections import defaultdict
import re
from .core import day,period,datestr,need,choice,ORDER_CHANNELS,in_team,norm
from .reports import month_end, ledger, roster, project, empty


def snapshot(s,u,month):
    raw=ledger(s,u,roster(s,u),month)
    # project removes individual payment entries and hidden fields in place.
    view=raw | dict(orders=[o.copy() for o in raw["orders"]],details=[],people=[],
                    channels=[],trend=[],totals=empty())
    return project(u,view),raw


def interval(args):
    if "start" in args:
        need("end" in args and "month" not in args,"请选择月份或完整日期范围")
        start,end=datestr(args["start"]),datestr(args["end"])
        need(start<=end,"开始日期不能晚于结束日期")
        return start,end
    if "end" in args:
        need("month" not in args,"请勿同时指定截止日与月份")
        return "1990-01-01",datestr(args["end"])
    month=period(args.get("month",day()[:7]))
    return month+"-01",month_end(month)


def compact(value):
    return re.sub(r"\s+","",norm(value)).casefold()


def order_rows(data):
    # Detail visibility comes only from the projected collections.
    return {o["id"]:o for group in ("cash_orders","contract_orders","orders") for o in data[group]}


class Directory:
    def __init__(self,u,data):
        self.records={}
        self.aliases=defaultdict(set)
        self.teams=set()
        self.sellers={}
        self.orders=order_rows(data)
        self.payers={p["payer"] for p in data["payments"] if p["payer"]}
        self.stores={r["store"] for r in data["inquiries"] if r.get("store")}
        self.stores.update(o["deal"]["extra"].get("store") for o in data["contract_orders"])
        self.stores.discard(None)
        self.accounts={i['account'] for i in data['inquiries'] if i['account']}
        for p in data["users"]:
            if p["role"] not in ("owner","sales","leader") or not in_team(u,p["id"],p["team"]):continue
            self.sellers[p["id"]]=p["name"]
            self.teams.add(p["team"])
            self.add("seller",p["id"],p["name"],"销售 · "+p["team"])
        for c in data["customers"]:
            self.add("customer",c["id"],c["name"],"客户 · "+self.sellers.get(c["owner_id"],c["team"])+" · "+c["acquired_on"]+" 建档",c["contact"])
        for o in self.orders.values():
            self.teams.add(o["team"])
            self.add("customer",o["customer_id"],o["name"],"签约客户 · "+self.sellers.get(o["owner_id"],o["team"])+" · "+o["signed_on"],o["unit"])
            self.add("order",o["id"],o["number"],o["name"]+" · "+o["signed_on"])
        for i in data["inquiries"]:
            if i["account"]:
                self.add("customer",i["customer_id"],i["account"],"询盘账号 · "+i["platform"])
        self.teams.discard("")

    def add(self,kind,key,name,detail,*others):
        if not key or not name:return
        k=(kind,key)
        self.records.setdefault(k,dict(kind=kind,id=key,label=name,detail=detail))
        for v in (name,*others):
            if compact(v):self.aliases[compact(v)].add(k)

    def search(self,value,kind="",*,partial=False):
        q=compact(value)
        if not q:return []
        subset=lambda keys:[self.records[k] for k in sorted(keys) if not kind or k[0]==kind]
        exact=subset(self.aliases.get(q,()))
        if exact or not partial or len(q)<2:return exact
        return subset({k for a,keys in self.aliases.items() if q in a for k in keys})

    def get(self,kind,key):
        record=self.records.get((kind,key))
        need(record,"查询对象不在当前可见范围，请重新选择",404,"NOT_FOUND")
        return record

    def resolve(self,args):
        scope=dict(args)
        for kind,field in (("customer","customer"),("seller","seller"),("order","external_no")):
            key=kind+"_id"
            if field in args:
                found=self.search(args[field],kind)
                need(found,"在当前权限内找不到指定对象",404,"NOT_FOUND")
                if key in args:found=[x for x in found if x["id"]==args[key]]
                need(len(found)==1,"有重名或条件冲突，请先确认对象编号",409,"CONFLICT")
                scope[key]=found[0]["id"]
            if key in scope:self.get(kind,scope[key])
        if "team" in args:need(args["team"] in self.teams,"此分组不在当前可见范围",404,"NOT_FOUND")
        if "channel" in args:choice(args["channel"],ORDER_CHANNELS,"渠道")
        return scope

    def find(self,args):
        q=compact(args["query"])
        kind=args.get("kind")
        exact=self.search(q,kind)
        candidates=self.search(q,kind,partial=True)
        offset=args.get("offset",0)
        return dict(total=len(candidates),exact=bool(exact),items=candidates[offset:offset+args.get("limit",10)])