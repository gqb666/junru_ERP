"""广告按店铺和投放周期登记。合同按签约月，调整按生效月，群报单不参与重复计数。"""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import json
from sqlalchemy import select
from . import config, reports, shops
from .models import Draft, now, uid
from .core import (Rule, CHANNELS, datestr, period, require, rights, txt, only, need,
                   cents, ratio, check_version, trace, norm, get, decrypt, encrypt)

AD="ad_period"
PLAN="ad_plan"
TOOLS=("全站推店","首位展示","SKA-竞争抢夺","SKA-店铺新客","SKA-个性化解决方案","搜索展播","SKA-跨境9.2","联营","其他")
STORES=tuple(dict.fromkeys(list(shops.FAMILY)+list(CHANNELS)))
COUNTS=("clicks","leads","target","phone_leads","wangwang_leads")
PLAN_MONEY=("budget","unit_goal","platform_fee","ad_discount","platform_discount")

def count(n,label):
    need(type(n) is int and 0<=n<=1000000000,label+"须为非负整数")
    return n

def store_name(raw):
    value=txt(raw,"店铺",64)
    need(value in STORES,"请从线上店铺或平台中选择")
    return value

def doc(row):
    return json.loads(decrypt(row.payload_enc))|dict(id=row.id,version=row.version,actor=row.actor_id)

def allowed(u,row):
    return u.role in ("owner","manager","admin") or row.actor_id==u.id

def entries(s,u,start,end,*,conflicts=False):
    if "view_ads" not in rights(u):return []
    q=select(Draft).where(Draft.kind.in_([AD,PLAN]),Draft.origin=="marketing",Draft.status=="已登记",
                          Draft.model_name.between(start,end)).order_by(Draft.model_name,Draft.created_at,Draft.id)
    if not conflicts and u.role not in ("owner","manager","admin"):q=q.filter_by(actor_id=u.id)
    return [doc(row) for row in s.scalars(q)]

def clean(d):
    need(d.get("kind") in ("ad","plan"),"请选择投放记录或月度计划")
    is_ad=d["kind"]=="ad"
    only(d,("id","version","kind","store","note",*(("start","end","tool","spend","clicks","leads") if is_ad else
          ("month","target","phone_leads","wangwang_leads",*PLAN_MONEY))))
    value=dict(kind=d["kind"],store=store_name(d.get("store")),note=txt(d.get("note"),"备注",240,False))
    if is_ad:
        a=datestr(d.get("start"),"开始日期")
        b=datestr(d.get("end") or a,"结束日期")
        need(a<=b and a[:7]==b[:7],"同一条投放需在同月，请按月拆开登记")
        value.update(month=a[:7],start=a,end=b,tool=txt(d.get("tool"),"投放工具",60),
                     spend=cents(d.get("spend"),"消耗"),clicks=count(d.get("clicks"),"点击次数"),
                     leads=count(d.get("leads"),"广告询盘量"))
    else:
        value.update(month=period(d.get("month")))
        for k in ("target","phone_leads","wangwang_leads"):
            value[k]=None if d.get(k) in (None,"") else count(d[k],"目标或平台信息量")
        for k in PLAN_MONEY:
            value[k]=None if d.get(k) in (None,"") else cents(d[k],"费用")
        need(any(value.get(k) is not None for k in ("target","phone_leads","wangwang_leads",*PLAN_MONEY)),"至少填写一项计划或费用")
        need(not value["platform_discount"] or value["platform_discount"]<=(value["platform_fee"] or 0),"平台减免不能大于基础费用")
    return value

def save(s,u,d):
    require(u,"edit_ads")
    value=clean(d)
    kind=AD if value["kind"]=="ad" else PLAN
    record=None
    if d.get("id"):
        record=get(s,Draft,d["id"])
        need(record.kind==kind and record.origin=="marketing" and record.status=="已登记" and allowed(u,record),"不可修改该记录",403,"FORBIDDEN")
        check_version(record,d.get("version"))
    month=value["month"]
    # Runs under the workspace write lock. Reject a repeated interval even for a new request id.
    check_overlap(value,entries(s,u,month,month,conflicts=True),record.id if record else "")
    if record:record.version+=1
    else:
        record=Draft(id=uid(),actor_id=u.id,kind=kind,origin="marketing",status="已登记",request_key="marketing:"+uid())
        s.add(record)
    record.model_name=month
    record.payload_enc=encrypt(config.serialize(value))
    record.fingerprint=config.hash_body(value)
    trace(s,u,"登记广告投放" if kind==AD else "更新平台计划",record.id,month+" · "+value["store"])
    return dict(id=record.id,message="投放已保存" if kind==AD else "店铺计划已保存",date=month+"-01")

def void(s,u,d):
    require(u,"edit_ads")
    only(d,("id","version"))
    row=get(s,Draft,d.get("id"))
    need(row.kind in (AD,PLAN) and row.origin=="marketing" and row.status=="已登记" and allowed(u,row),"无权操作",403,"FORBIDDEN")
    check_version(row,d.get("version"))
    row.status="已作废";row.version+=1
    trace(s,u,"作废投放或计划",row.id,row.model_name)
    return dict(message="记录已作废，已从统计中移除")

def unit(total,n):
    return None if not n or total is None else int((Decimal(total)/n).quantize(Decimal("1"),rounding=ROUND_HALF_UP))

def fraction(a,b):
    return float(ratio(Decimal(str(a)),Decimal(str(b)))) if a is not None and b else None

def basic(rows):
    spend=sum(x["spend"] for x in rows)
    clicks=sum(x["clicks"] for x in rows)
    leads=sum(x["leads"] for x in rows)
    return dict(spend=spend,clicks=clicks,leads=leads,cpc=unit(spend,clicks),lead_cost=unit(spend,leads),ctr=fraction(leads,clicks))

def advertising(records,month,store="",tool=""):
    chosen=[r for r in records if r["month"]==month and (not store or store==r["store"])]
    ads=[x for x in chosen if x["kind"]=="ad" and (not tool or tool==x["tool"])]
    plans=[x for x in chosen if x["kind"]=="plan" and not tool]
    def project(rows,ps):
        stats=basic(rows)
        missing={r["store"] for r in rows}-{p["store"] for p in ps}
        def total(k):
            return sum(p[k] for p in ps) if ps and not missing and all(p.get(k)!=None for p in ps) else None
        target=total("target");budget=total("budget")
        cost=stats["lead_cost"];goal=total("unit_goal") if len(ps)==1 else None
        return stats|dict(target=target,completion=fraction(stats["leads"],target),budget=budget,unit_goal=goal,
           cost_gap=goal-cost if goal!=None and cost!=None else None,
           variance=fraction(stats["spend"]-budget,budget) if budget else None,platform_fee=total("platform_fee"))
    groups=defaultdict(list)
    for row in ads:groups[row["store"],row["start"],row["end"]].append(row)
    stages=[dict(store=k[0],start=k[1],end=k[2],**basic(v)) for k,v in sorted(groups.items(),key=lambda pair:pair[0][1:])]
    shops_=[dict(store=key,**project([x for x in ads if x["store"]==key],[p for p in plans if p["store"]==key]))
            for key in sorted({x["store"] for x in ads+plans})]
    tools=[dict(tool=key,**basic([x for x in ads if x["tool"]==key])) for key in sorted({x["tool"] for x in ads})]
    return dict(month=month,totals=project(ads,plans),plans=plans,stores=shops_,stages=stages,tools=tools,
                rows=[x|basic([x]) for x in sorted(ads,key=lambda t:(t["start"],t["store"],t["tool"]))])

def week(when):
    n=int(when[-2:])
    return ("01–07","08–14","15–21","22–28","29–月末")[min((n-1)//7,4)]

def online(view,records,month,grants,store="",seller_id=""):
    """Use projected facts only. Keep platform-reported leads separate from unique CRM inquiries."""
    can_i="view_inquiries" in grants
    can_c="view_contracts" in grants
    can_a="view_ads" in grants and not seller_id
    staff={x["id"]:x["name"] for x in view["users"]}
    facts=defaultdict(list)
    def add(key,person,dt,kind,obj):
        if (not store or key==store) and (not seller_id or person==seller_id):
            facts[dt[:7]].append((key,person,dt,kind,obj))
    for i in view["inquiries"] if can_i else []:
        add(i["store"] or i["platform"],i["owner_id"],i["date"],"lead",i)
    for o in view["contract_orders"] if can_c else []:
        if o["channel"] not in CHANNELS:continue
        key=o["deal"]["extra"].get("store") or o["channel"]
        add(key,o["owner_id"],o["signed_on"],"contract",o)
        for adj in o["changes"]:add(key,o["owner_id"],adj["effective_on"],"change",(o,adj["amount"]))
    for x in records if can_a else []:
        add(x["store"],"",x.get("end") or x["month"]+"-01",x["kind"],x)

    def summary(rows,costs=True):
        grouped=defaultdict(list)
        for k,p,dt,t,o in rows:grouped[t].append(o)
        sales=new_sales=profit=new_profit=missing=new_missing=0
        signed=grouped["contract"]
        for order,amount in [(o,o["amount"]) for o in signed]+grouped["change"]:
            first=order["category"]=="首购"
            sales+=amount
            if first:new_sales+=amount
            rate=order["deal"]["extra"].get("rate")
            if rate is None:
                missing+=1;new_missing+=int(first)
            else:
                gross=int((Decimal(amount)*Decimal(rate)/100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
                profit+=gross
                if first:new_profit+=gross
        first_count=sum(o["category"]=="首购" for o in signed)
        leads=grouped["lead"]
        effective=sum(i["status"]=="有效" for i in leads)
        invalid=sum(i["status"]=="无效" for i in leads)
        phones=sum(i["status"]=="有效" and bool(i["phone_mask"]) for i in leads)
        out={}
        if can_i:
            out.update(inquiries=len(leads),effective=effective,invalid=invalid,invalid_rate=fraction(invalid,len(leads)),
                       duplicates=sum(i["status"]=="重复" for i in leads),pending=sum(i["status"]=="待核" for i in leads),
                       phones=phones,phone_rate=fraction(phones,effective))
        if can_c:
            out.update(orders=len(signed),first=first_count,repeat=sum(o["category"]=="复购" for o in signed),
                       unclassified=sum(o["category"]=="待核" for o in signed),sales=sales,new_sales=new_sales,
                       profit=None if missing else profit,new_profit=None if new_missing else new_profit,missing_margin=missing)
        if can_i and can_c:
            out.update(conversion=fraction(first_count,effective),order_rate=fraction(len(signed),effective))
        if costs and can_a:
            ads=grouped["ad"];ps=grouped["plan"]
            def total(k):
                return sum(p[k] for p in ps) if ps and all(p.get(k) is not None for p in ps) else None
            planned=total("budget");target=total("target");base=total("platform_fee")
            spend=sum(a["spend"] for a in ads) if ads else None
            ad_cut=sum(p.get("ad_discount") or 0 for p in ps)
            base_cut=sum(p.get("platform_discount") or 0 for p in ps)
            # A missing shop plan or ad entry makes a portfolio ROI misleading.
            seen={k for k,_,_,t,_ in rows if t in ("contract","ad","change","plan")}
            covered=seen<={p["store"] for p in ps} and seen<={x["store"] for x in ads}
            net=None if not covered or base is None or spend is None or ad_cut>spend else spend+base-ad_cut-base_cut
            raw=total("wangwang_leads");phone=total("phone_leads")
            platform_count=raw+phone if raw is not None and phone is not None and seen<={p["store"] for p in ps} else None
            out.update(spend=spend,platform_fee=base,net_cost=net,target=target,budget=planned,
                       platform_count=platform_count,phone_leads=phone,wangwang_leads=raw,
                       budget_gap=fraction(spend-planned,planned) if planned and spend is not None else None,
                       ad_cost=unit(spend,platform_count),full_cost=unit(spend+base,platform_count) if covered and spend is not None and base is not None else None,
                       progress=fraction(platform_count,target))
            if can_c:out.update(roi=fraction(out["profit"],net),new_roi=fraction(out["new_profit"],net),
                                   store_roi=fraction(out["profit"],spend+base) if covered and spend!=None and base!=None else None)
            if can_i:out["effective_cost"]=unit(spend,effective) if seen<={x["store"] for x in ads} else None
        return out
    def blocks(mode):
        groups=defaultdict(list)
        for row in facts[month]:
            key,p,dt,t,_=row
            if mode!="store" and t in ("ad","plan"):continue
            groups[{"store":key,"seller":p,"week":week(dt)}[mode]].append(row)
        return [dict(label=staff.get(k,"未分配") if mode=="seller" else k,**summary(rows,mode=="store")) for k,rows in sorted(groups.items())]
    history=[]
    for offset in (-12,*range(-5,1)):
        m=reports.month_shift(month,offset)
        history.append(dict(label=m,has_data=bool(facts[m]),**summary(facts[m])))
    current=history[-1]
    comparisons=[]
    for label,prev in (("环比",history[-2]),("同比",history[0])):
        comparisons.append(dict(label=label,base_month=prev["label"],**{
            k:fraction(v-prev[k],abs(prev[k])) if v is not None and prev.get(k) and prev["has_data"] and current["has_data"] else None
            for k,v in current.items() if k not in ("label","has_data")}))
    return dict(month=month,stores=blocks("store"),sellers=blocks("seller"),weeks=blocks("week"),
                trend=history,comparisons=comparisons,totals=summary(facts[month]),sources=dict(inquiries=can_i,contracts=can_c,ads=can_a))

def snapshot(s,u,view,month,store="",tool="",seller_id="",include="both"):
    grants=rights(u)
    out={}
    ads=include in ("ads","both") and "view_ads" in grants
    metrics=include in ("online","both") and "view_online" in grants
    if not (ads or metrics):return out
    start=reports.month_shift(month,-12) if metrics else month
    rows=entries(s,u,start,month)
    if ads:out.update(ad_monitor=advertising(rows,month,store,tool),ad_tools=list(TOOLS),ad_stores=list(STORES))
    if metrics:out["online"]=online(view,rows,month,grants,store,seller_id)
    return out

def save_batch(s,u,d):
    require(u,"edit_ads")
    only(d,("month","rows","confirmed"))
    month=period(d.get("month"))
    items=d.get("rows")
    need(d.get("confirmed") is True and isinstance(items,list) and 0<len(items)<=400,"请核对后确认，每批最多 400 条")
    validated=[]
    for item in items:
        need(isinstance(item,dict) and item.get("kind")=="ad" and "id" not in item,"批量只支持新增投放")
        candidate=clean(item)
        need(candidate["month"]==month,"投放记录与当前月份不符")
        validated.append(candidate)
    existing=entries(s,u,month,month,conflicts=True)
    for item in validated:
        check_overlap(item,existing)
        existing.append(item)
    for item in validated:
        write_new(s,u,item)
    trace(s,u,"批量导入广告",month,str(len(items))+" 条")
    return dict(count=len(items),date=month+"-01",message="已导入 "+str(len(items))+" 条投放")

def write_new(s,u,item):
    record=Draft(id=uid(),actor_id=u.id,kind=AD,origin="marketing",status="已登记",request_key="marketing:"+uid(),
                 model_name=item["month"],payload_enc=encrypt(config.serialize(item)),fingerprint=config.hash_body(item))
    s.add(record)
    return record

def check_overlap(value,existing,skip=""):
    for x in existing:
        if x["store"]!=value["store"] or x["kind"]!=value["kind"] or (skip and x.get("id")==skip):continue
        if value["kind"]=="plan":raise Rule("该店铺已有本月计划，请直接修改或联系负责人",409,"CONFLICT")
        if norm(x["tool"]).casefold()==norm(value["tool"]).casefold() and value["start"]<=x["end"] and x["start"]<=value["end"]:
            raise Rule(f'{value["store"]} {value["tool"]} {value["start"]} 的投放日期重叠，请修改已有记录',409,"CONFLICT")