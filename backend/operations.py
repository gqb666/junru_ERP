"""广告按店铺和投放周期登记。合同按签约月，调整按生效月，群报单不参与重复计数。"""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import json
from sqlalchemy import select
from . import config, reports, shops
from .store_sources import canonical_ad, parent, PROGRAMS, matches, retired, label as source_label
from .models import Draft, now, uid
from .core import (Rule, CHANNELS, datestr, period, require, rights, txt, only, need,
                   cents, ratio, check_version, trace, norm, get, decrypt, encrypt)

AD="ad_period"
PLAN="ad_plan"
TOOLS=("全站推店","首位展示","SKA-竞争抢夺","SKA-店铺新客","SKA-个性化解决方案","搜索展播","SKA-跨境9.2","其他")
STORES=tuple(k for k in dict.fromkeys(list(shops.FAMILY)+list(CHANNELS)) if k not in PROGRAMS)
COUNTS=("clicks","leads","target","phone_leads","wangwang_leads")
PLAN_MONEY=("budget","unit_goal","platform_fee","ad_discount","platform_discount")

def count(n,label):
    need(type(n) is int and 0<=n<=1000000000,label+"须为非负整数")
    return n

def store_name(raw):
    value=txt(raw,"店铺",64)
    need(not retired(value),"联营已停用，历史记录仅供查询。")
    need(value in STORES,"请从线上店铺或平台中选择：" + "、".join(STORES))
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
    return [canonical_ad(doc(row)) for row in s.scalars(q)]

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
    need(not retired(value.get("tool")),"联营已停用，历史投放仅供查询。")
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
        need(not retired(canonical_ad(doc(record))["store"]),"历史联营记录仅供查询。")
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
    only(d,("id","ids","version"))
    ids=d.get("ids") or ([d.get("id")] if d.get("id") else [])
    need(isinstance(ids,list) and 0<len(ids)<=400,"请提供要作废的记录。",422,"TASK_INPUT")
    changed=[]
    for ident in ids:
        row=get(s,Draft,ident)
        need(row.kind in (AD,PLAN) and row.origin=="marketing" and row.status=="已登记" and allowed(u,row),"无权操作",403,"FORBIDDEN")
        check_version(row,d.get("version"))
        need(not retired(canonical_ad(doc(row))["store"]),"历史联营记录仅供查询。")
        row.status="已作废";row.version+=1
        changed.append(row.id)
        trace(s,u,"作废投放或计划",row.id,row.model_name)
    return dict(message=("记录已作废，已从统计中移除" if len(changed)==1 else f"已作废 {len(changed)} 条记录，已从统计中移除"),count=len(changed),ids=changed)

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
    candidates=(canonical_ad(raw) for raw in records if raw["month"]==month)
    chosen=[r for r in candidates if matches(r["store"],store)]
    ads=[x for x in chosen if x["kind"]=="ad" and (not tool or tool==x["tool"])]
    plans=[x for x in chosen if x["kind"]=="plan" and not tool]
    def project(rows,ps):
        stats=basic(rows)
        missing={parent(r["store"]) for r in rows}-{p["store"] for p in ps}
        def total(k):
            return sum(p[k] for p in ps) if ps and not missing and all(p["store"] not in PROGRAMS and p.get(k)!=None for p in ps) else None
        target=total("target");budget=total("budget")
        cost=stats["lead_cost"];goal=total("unit_goal") if len(ps)==1 else None
        return stats|dict(target=target,completion=fraction(stats["leads"],target),budget=budget,unit_goal=goal,
           cost_gap=goal-cost if goal!=None and cost!=None else None,
           variance=fraction(stats["spend"]-budget,budget) if budget else None,platform_fee=total("platform_fee"))
    groups=defaultdict(list)
    for row in ads:groups[row["store"],row["start"],row["end"]].append(row)
    stages=[dict(store=k[0],start=k[1],end=k[2],**basic(v)) for k,v in sorted(groups.items(),key=lambda pair:pair[0][1:])]
    shops_=[dict(store=key,**project([x for x in ads if parent(x["store"])==key],[p for p in plans if parent(p["store"])==key]))
            for key in sorted({parent(x["store"]) for x in ads+plans})]
    historic=any(x["store"] in PROGRAMS for x in chosen)
    sources=[dict(store=parent(key),source=source_label(key) if historic else key,**basic([x for x in ads if x["store"]==key]))
             for key in sorted({x["store"] for x in ads})]
    tools=[dict(tool=key,**basic([x for x in ads if x["tool"]==key])) for key in sorted({x["tool"] for x in ads})]
    return dict(month=month,totals=project(ads,plans),plans=plans,stores=shops_,breakdown=sources,has_archive=historic,stages=stages,tools=tools,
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
    # Count each approved customer's canonical inquiry once, attributed to the original acquisition period.
    # Count before filtering the signing store or seller. Those belong to the order, not the lead.
    converted=set()
    if can_i and can_c:
        leads_by_id={i["id"]:i for i in view["inquiries"] if i.get("id") and i.get("status")=="有效"}
        for order in view["contract_orders"]:
            lead=leads_by_id.get(order.get("inquiry_id"))
            if (lead and order.get("status","已审核")=="已审核" and order.get("channel") in CHANNELS
                and order["signed_on"]>=lead["date"] and order["signed_on"][:7]==lead["date"][:7]):
                converted.add(lead["id"])
    def add(key,person,dt,kind,obj):
        if matches(key,store) and (not seller_id or person==seller_id):
            facts[dt[:7]].append((key,person,dt,kind,obj))
    for i in view["inquiries"] if can_i else []:
        add(i["store"] or i["platform"],i["owner_id"],i["date"],"lead",i)
    for o in view["contract_orders"] if can_c else []:
        if o["channel"] not in CHANNELS or o.get("status","已审核")!="已审核":continue
        key=o["deal"]["extra"].get("store") or o["channel"]
        add(key,o["owner_id"],o["signed_on"],"contract",o)
        for adj in o["changes"]:add(key,o["owner_id"],adj["effective_on"],"change",(o,adj["amount"]))
    for x in records if can_a else []:
        x=canonical_ad(x)
        add(x["store"],"",x.get("end") or x["month"]+"-01",x["kind"],x)

    def summary(rows,costs=True):
        grouped=defaultdict(list)
        for k,p,dt,t,o in rows:grouped[t].append(o)
        sales=new_sales=profit=new_profit=0
        missing=set();new_missing=set()
        signed=grouped["contract"]
        for order,amount in [(o,o["amount"]) for o in signed]+grouped["change"]:
            first=order["category"]=="首购"
            sales+=amount
            if first:new_sales+=amount
            rate=order["deal"]["extra"].get("rate")
            if rate is None:
                ref=order.get("id") or id(order)
                missing.add(ref)
                if first:new_missing.add(ref)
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
                       profit=None if missing else profit,new_profit=None if new_missing else new_profit,missing_margin=len(missing))
        if can_i and can_c:
            won=sum(i.get("id") in converted and i["status"]=="有效" for i in leads)
            out.update(converted=won,customer_rate=fraction(won,effective),
                       conversion=fraction(first_count,effective),order_rate=fraction(len(signed),effective))
        if costs and can_a:
            ads=grouped["ad"];ps=grouped["plan"]
            seen={parent(key) for key,*_ in rows}
            planned_stores={plan["store"] for plan in ps}
            spend_by_store=defaultdict(int)
            for record in ads:spend_by_store[parent(record["store"])]+=record["spend"]
            has_ads=bool(ads) and seen<=set(spend_by_store)
            has_plan=bool(ps) and seen<=planned_stores and not planned_stores.intersection(PROGRAMS)
            def total(k):
                return sum(p[k] for p in ps) if has_plan and all(p.get(k) is not None for p in ps) else None
            planned=total("budget");target=total("target");base=total("platform_fee")
            spend=sum(a["spend"] for a in ads) if ads else None
            ad_cut=sum(p.get("ad_discount") or 0 for p in ps)
            base_cut=sum(p.get("platform_discount") or 0 for p in ps)
            # Include stores with only inquiries. An empty cost cell is different from a recorded zero.
            covered=has_plan and has_ads and base is not None
            valid_discounts=all((p.get("ad_discount") or 0)<=spend_by_store.get(p["store"],0)
                                and (p.get("platform_discount") or 0)<=(p.get("platform_fee") or 0) for p in ps)
            net=spend+base-ad_cut-base_cut if covered and valid_discounts else None
            raw=total("wangwang_leads");phone=total("phone_leads")
            platform_count=raw+phone if raw is not None and phone is not None else None
            out.update(spend=spend,platform_fee=base,net_cost=net,target=target,budget=planned,
                       platform_count=platform_count,phone_leads=phone,wangwang_leads=raw,
                       budget_gap=fraction(spend-planned,planned) if planned and has_ads else None,
                       ad_cost=unit(spend,platform_count) if has_ads else None,full_cost=unit(spend+base,platform_count) if covered else None,
                       progress=fraction(platform_count,target))
            if can_c:out.update(roi=fraction(out["profit"],net),new_roi=fraction(out["new_profit"],net),
                                   store_roi=fraction(out["profit"],spend+base) if covered else None)
            if can_i:out["effective_cost"]=unit(spend,effective) if has_ads else None
        return out
    historic=any(row[0] in PROGRAMS for row in facts[month])
    def blocks(mode):
        groups=defaultdict(list)
        for row in facts[month]:
            key,p,dt,t,_=row
            if mode not in ("store","source") and t in ("ad","plan"):continue
            if mode=="source" and t=="plan":continue
            groups[{"store":parent(key),"source":key,"seller":p,"week":week(dt)}[mode]].append(row)
        if mode=="source":
            out=[]
            for k,items in sorted(groups.items()):
                row=dict(label=source_label(k) if historic else k,store=parent(k),**summary(items,False))
                if can_a:
                    spend=[o["spend"] for *_,kind,o in items if kind=="ad"]
                    row["spend"]=sum(spend) if spend else None
                    if can_i:row["effective_cost"]=unit(row["spend"],row["effective"])
                out.append(row)
            return out
        return [dict(label=staff.get(k,"未分配") if mode=="seller" else k,**summary(rows,mode=="store")) for k,rows in sorted(groups.items())]
    stores=blocks("store")
    gaps=[]
    def gap(code,issue,effect,next_step):
        gaps.append(dict(store=key,code=code,issue=issue,effect=effect,next=next_step))
    plans={x["store"]:x for _,_,_,kind,x in facts[month] if kind=="plan"}
    for key in set(plans).intersection(PROGRAMS):
        gap("legacy_plan","广告方案下有单独计划","全店费用和 ROI","请核对历史重复费用，确认前不算投入产出比")
    detailed_channels={shops.base(item["label"]) for item in stores if item["label"] in shops.FAMILY}
    for item in stores:
        key=item["label"]
        mixed=key in detailed_channels
        if can_a:
            if mixed:
                gap("source","平台与店铺明细并存","分店核算和投入归属","先核对未分店的询盘与合同，已分店的费用不要重复登记")
            if item["spend"] is None and not mixed:
                gap("no_spend","没有投放记录","询盘成本、总投入和 ROI","补录当月消耗，无投放时登记 0 元")
            p=plans.get(key)
            if not p and not mixed:
                gap("no_plan","没有月度计划","店铺费用和 ROI","补充月度计划")
            elif p:
                if p.get("platform_fee") is None:
                    gap("no_fee","平台基础费未填","总投入和 ROI","补充基础费，无费用时填 0")
                if (p.get("ad_discount") or 0)>(item.get("spend") or 0) and item.get("spend") is not None:
                    gap("discount","广告减免大于本店消耗","减免后投入和 ROI","核对本店投放和月度计划")
        if can_c and item["missing_margin"]:
            gap("no_rate",str(item["missing_margin"])+" 份合同缺少利润率","预估毛利和 ROI","在成交表补充预估利润率")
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
    return dict(month=month,stores=stores,breakdown=blocks("source"),has_archive=historic,gaps=gaps,sellers=blocks("seller"),weeks=blocks("week"),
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
    value=canonical_ad(value)
    for x in existing:
        x=canonical_ad(x)
        if x["store"]!=value["store"] or x["kind"]!=value["kind"] or (skip and x.get("id")==skip):continue
        if value["kind"]=="plan":raise Rule("该店铺已有本月计划，请直接修改或联系负责人",409,"CONFLICT")
        if norm(x["tool"]).casefold()==norm(value["tool"]).casefold() and value["start"]<=x["end"] and x["start"]<=value["end"]:
            raise Rule(f'{value["store"]} {value["tool"]} {value["start"]} 的投放日期重叠，请修改已有记录',409,"CONFLICT")
