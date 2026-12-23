"""One explicit source -> destination action, independent of model text."""
from __future__ import annotations
import asyncio
from datetime import date
import json

import anyio
from sqlalchemy import select

from . import (admin,ai_access,assistant,commerce,config,inquiry_overlap,query_runtime,
               shop_agent,shops,store_analytics,trading)
from .core import can_sell,choice,in_team,need,norm,only,require,rights,trace,txt
from .models import Draft,Inquiry,User


def options(s,u):
    model,_=admin.effective(s,u)
    flags=ai_access.flags(u,model)
    if "shop_chat" not in flags or shop_agent.DETAIL not in shop_agent.allowed(u) or "inquiry" not in rights(u):
        return None
    stores=[k for k in shop_agent.shops() if k in shops.PLATFORMS and not shops.retired(k)]
    owners=[dict(id=m.id,name=m.name,team=m.team) for m in s.scalars(select(User).order_by(User.name))
            if can_sell(m) and in_team(u,m.id,m.team)]
    return dict(stores=stores,owners=owners,draft="entry" in flags and "draft" in rights(u))


def permission(s,u,spec):
    require(u,"inquiry")
    model,_=admin.effective(s,u)
    flags=ai_access.flags(u,model)
    need("shop_chat" in flags and shop_agent.DETAIL in shop_agent.allowed(u),
         "需要 1688 智能体和询盘明细权限。",403,"FORBIDDEN")
    if spec["destination"]=="draft":
        ai_access.require_flag(u,"entry",model)
        require(u,"draft")
    stores=shop_agent.shops()
    for store in spec["stores"]:
        need(store in stores and store in shops.PLATFORMS and not shops.retired(store),
             "所选店铺已停用或未授权。",403,"FORBIDDEN")
    seller=trading.salesman(s,u,spec["owner"])
    return [shop_agent.scope(u,flags),seller.id,seller.team,seller.version]


def validate(d):
    only(d,("stores","owner","destination"))
    names=d.get("stores")
    need(isinstance(names,list) and len(names)>0 and all(isinstance(k,str) for k in names)
         and len(names)==len(set(names)),"请选择不同的授权店铺。")
    return dict(stores=names,owner=txt(d.get("owner"),"跟进人员",48),
                destination=choice(d.get("destination","draft"),("draft","register"),"保存方式"))


async def collect(identity,spec,day,limit):
    """Keep platform calls outside DB locks. Check the grant around every store."""
    date.fromisoformat(day)
    def read(name):
        identity.checkpoint()
        link=store_analytics.authorized(name,False)
        sample=inquiry_overlap.read_day(identity,name,link,day)
        identity.checkpoint()
        return link,sample
    async def one(name):
        async with query_runtime.slot(identity.actor,limit,True):
            return await anyio.to_thread.run_sync(read,name)
    values=await asyncio.gather(*(one(k) for k in spec["stores"]),return_exceptions=True)
    for value in values:
        if isinstance(value,BaseException):raise value
    return values


def existing(s,u,day,stores):
    # Coordinate with existing manual registration. Check exact account case
    # even on databases configured with case-insensitive string collation.
    have=set(s.execute(select(Inquiry.platform,Inquiry.account).where(
        Inquiry.date==day,Inquiry.platform.in_(stores))).tuples())
    for body in s.scalars(select(Draft.payload_enc).filter_by(actor_id=u.id,kind="inquiry",status="待确认")):
        for item in json.loads(config.decrypt(body))["records"]:
            if item.get("date")==day and item.get("platform") in stores:
                have.add((item["platform"],item.get("account")))
    return have


def store(s,u,job,spec,values):
    """Within a single write lock: revalidate, reconcile, write and record the receipt."""
    who=trading.salesman(s,u,spec["owner"])
    have=existing(s,u,job.business_day,spec["stores"])
    items=[]
    count=skipped=bad=0
    gaps=[]
    for link,row in values:
        need(row.day==job.business_day and row.store in spec["stores"],"采集范围已变化。",409)
        if row.missing:gaps.append(row.store+" "+row.missing)
        for account in sorted(row.chats|row.crm):
            count+=1
            if not account or len(account)>128 or norm(account)!=account:
                bad+=1
                continue
            if (row.store,account) in have:
                skipped+=1
                continue
            have.add((row.store,account))
            items.append(dict(date=row.day,account=account,platform=row.store,owner_id=who.id,team=who.team,phone=""))
    result=dict(observed=count,skipped=skipped,invalid=bad,gaps=gaps,created=len(items),date=job.business_day)
    if spec["destination"]=="draft":
        for start in range(0,len(items),30):
            rows=items[start:start+30]
            draft=assistant.put_draft(s,u,"inquiry","workflow","1688 询盘采集",
                dict(records=rows,warnings=[[] for _ in rows]),f"workflow:{job.id}:{start}",config.hash_body(rows))
            result.setdefault("drafts",[]).append(draft.id)
            result.setdefault("draft",draft.id)
        action="起草"
    else:
        tally={}
        for item in items:
            added=trading.add_inquiry(s,u,item,"workflow")
            s.flush()
            status=added["status"]
            tally[status]=tally.get(status,0)+1
        result["counts"]=tally
        action="登记"
    # The caller holds the store binding lock until the database commit.
    summary=f"{job.business_day} · 店内去重后 {count} 条，{action} {len(items)} 条，已有 {skipped} 条"
    if gaps:summary+="。来源不全，已核实部分已处理，可稍后补采"
    if bad:summary+=f"。另有 {bad} 条账号待核实"
    trace(s,u,"执行询盘采集",job.id,summary)
    return ("partial" if gaps or bad else "done"),dict(**result,summary=summary)
