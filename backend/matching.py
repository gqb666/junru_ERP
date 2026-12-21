"""Approved sales are the source of the deal worksheet. No second posting is created."""
from collections import defaultdict
from sqlalchemy import select
from sqlalchemy.orm import load_only
from . import shops, deals
from .config import sign, serialize
from .core import (ORDER_CHANNELS, check_version, choice, get, in_team, need, only,
                   require, rights, trace, visible_inquiry)
from .models import Customer, Inquiry, Sale, User, now


def contract(o):
    return {k:getattr(o,k) for k in ("id","version","unit","customer_id","inquiry_id","signed_on","channel")}


def root(i):
    return i.first_id if i.status=="重复" else i.id


class History:
    """Build indexes once per snapshot or locked command. No historical data leaves this service."""
    def __init__(self,s):
        self.rows={}
        self.names=defaultdict(set)
        self.phones=defaultdict(set)
        self.customers=defaultdict(set)
        self.sellers={}
        query=(select(Inquiry,Customer.name,User.name)
               .options(load_only(Inquiry.id,Inquiry.version,Inquiry.account,Inquiry.customer_id,Inquiry.platform,
                                  Inquiry.phone_tag,Inquiry.date,Inquiry.first_id,Inquiry.status,Inquiry.created_by,
                                  Inquiry.owner_id,Inquiry.team))
               .join(Customer,Customer.id==Inquiry.customer_id).join(User,User.id==Inquiry.owner_id)
               .where(Inquiry.status.in_(("有效","重复")),Customer.stage!="已关联"))
        for i,name,seller in s.execute(query):
            self.rows[i.id]=i
            self.sellers[i.owner_id]=seller
            self.customers[i.customer_id].add(i.id)
            if i.phone_tag:self.phones[i.phone_tag].add(i.id)
            for value in (name,i.account):
                key=shops.identity(value)
                if key:self.names[key].add(i.id)

    def choices(self,o,c,base):
        if base=="线下开发":return {}
        ids=set(self.customers.get(o["customer_id"],()))
        if c and c.phone_tag:ids.update(self.phones.get(c.phone_tag,()))
        for value in (o["unit"],c.name if c else ""):
            ids.update(self.names.get(shops.identity(value),()))
        rows={}
        for key in sorted(ids,key=lambda k:(self.rows[k].date,k),reverse=True):
            i=self.rows[key]
            if i.date>o["signed_on"] or base not in ("待定",shops.base(i.platform)):continue
            first=self.rows.get(root(i))
            if not first or first.status!="有效" or first.date>i.date:continue
            # Different known numbers make a name-only match unsafe.
            if c and i.customer_id!=c.id and i.phone_tag and c.phone_tag and i.phone_tag!=c.phone_tag:continue
            rows[key]=i
        return rows

    def resolve(self,o,c,extra,u,grants):
        flow=extra.get("flow",{})
        base=flow.get("base",o["channel"])
        options=self.choices(o,c,base)
        stored=flow.get("choice") if flow else o.get("inquiry_id")
        if stored:
            state="manual" if stored in options else "stale"
            selected=options.get(stored)
        elif flow.get("manual"):
            state,selected="manual",None
        elif len(options)==1:
            state,selected="auto",next(iter(options.values()))
        else:
            state="multiple" if options else "offline" if base=="线下开发" else "none"
            selected=None
        verified=bool(flow.get("verified") and state!="stale")
        if selected and verified and flow.get("source")!=[selected.date,selected.platform,root(selected)]:
            state,selected,verified="stale",None,False
        allowed="view_inquiries" in grants
        visible={k:i for k,i in options.items() if allowed and visible_inquiry(u,i)
                 and visible_inquiry(u,self.rows[root(i)])}
        hidden=not allowed or (selected is not None and selected.id not in visible) or (options and not visible)
        candidates=[]
        for i in visible.values():
            reason=("同一客户" if i.customer_id==o["customer_id"] else
                    "联系电话一致" if c and i.phone_tag and c.phone_tag==i.phone_tag else "名称或账号一致")
            candidates.append(dict(id=i.id,date=i.date,account=i.account,platform=shops.base(i.platform),
                    store=shops.parent(shops.detail(i.platform)),status=i.status,seller=self.sellers[i.owner_id],reason=reason))
        # Also bind invisible candidates. Losing access or a second inquiry arriving
        # must invalidate a previously displayed unique suggestion.
        stamp=[(i.id,i.version,i.date,i.platform,root(i),self.rows[root(i)].version) for i in options.values()]
        token=sign("deal-match",serialize([u.id,o["id"],o["version"],base,allowed,stamp,sorted(visible)]))
        match=dict(state="hidden" if hidden else state,verified=verified,token=token,
                   selected_id=selected.id if selected and not hidden else "",candidates=[] if hidden else candidates)
        if verified:match.update(actor=flow.get("actor",""),at=flow.get("at",""))
        return match,selected,visible,state

    def project(self,o,c,extra,u,grants):
        match,selected,_,_=self.resolve(o,c,extra,u,grants)
        flow=extra.get("flow",{})
        if not flow.get("manual"):
            o["channel"]=shops.base(selected.platform) if selected else flow.get("base",o["channel"])
        o["inquiry_id"]=root(selected) if selected else None
        if selected and match["selected_id"]:
            extra.pop("lead_on",None)
            if shops.detail(selected.platform):extra.setdefault("store",shops.parent(shops.detail(selected.platform)))
            return match,selected.date
        return match,None


def on_approval(s,u,o,c):
    """Resolve globally at the approval boundary, even when the reviewer cannot open inquiries."""
    note,extra=deals.unpack(o.note)
    original=o.channel
    options=History(s).choices(contract(o),c,original)
    selected=next(iter(options.values())) if len(options)==1 else None
    # A suggestion made while entering the order never settles an ambiguity.
    o.inquiry_id=root(selected) if selected else None
    if selected:o.channel=shops.base(selected.platform)
    extra["flow"]={"base":original}
    o.note=deals.pack(note,extra)
    trace(s,u,"成交关联询盘",o.id,"自动关联" if selected else "待选择询盘" if options else "线下开发" if original=="线下开发" else "暂无匹配")


def verify(s,u,d):
    """Validate the current candidate set under db.write's workspace lock, then update only attribution."""
    require(u,"verify_contracts")
    only(d,("id","version","match_token","inquiry_id","channel","category","extra"))
    o=get(s,Sale,d.get("id"))
    need(in_team(u,o.owner_id,o.team),"不在当前数据权限内",403)
    check_version(o,d.get("version"))
    need(o.status=="已审核","审核通过后才可核对成交资料")
    note,prior=deals.unpack(o.note)
    flow=prior.get("flow",{})
    history=History(s)
    match,selected,visible,state=history.resolve(contract(o),s.get(Customer,o.customer_id),prior,u,rights(u))
    need(d.get("match_token")==match["token"],"匹配结果已变化，请刷新后重新核对",409,"STALE_VERSION")
    hidden=match["state"]=="hidden"
    if hidden:
        need("inquiry_id" not in d and "channel" not in d,"无权修改询盘关联",403,"FORBIDDEN")
        need(state not in ("multiple","stale"),"请由有询盘权限的负责人核对",403,"FORBIDDEN")
        channel=o.channel
    else:
        need("inquiry_id" in d or state not in ("multiple","stale"),"请先选择一条询盘或明确暂不关联")
        key=d.get("inquiry_id",match["selected_id"])
        need(isinstance(key,str) and (not key or key in visible),"该询盘不在当前匹配范围，请重新核对")
        selected=visible.get(key)
        channel=choice(d.get("channel",o.channel),ORDER_CHANNELS,"获客渠道")
        if selected:
            actual=shops.base(selected.platform)
            need(channel in ("待定",actual),"选择的询盘与获客渠道不符")
            channel=actual
    patch=d.get("extra",{})
    only(patch,deals.FIELDS)
    values={k:v for k,v in prior.items() if k in deals.FIELDS}
    if selected and not hidden:
        values.pop("lead_on",None)
        if selected.id!=match["selected_id"]:values.pop("store",None)
        if shops.detail(selected.platform):values.setdefault("store",shops.parent(shops.detail(selected.platform)))
    if not selected and channel!=o.channel:values.pop("store",None)
    values.update(patch)
    info=deals.clean_extra(values,channel,selected.date if selected and not hidden else None,prior.get("store"))
    category=choice(d.get("category",o.category),("首购","复购","待核"),"购买类型")
    old_review=prior.get("review")
    if old_review:
        changed=(category!=o.category or channel!=o.channel or
                 info!={k:v for k,v in prior.items() if k in deals.FIELDS} or
                 (not hidden and match["selected_id"]!=(selected.id if selected else "")))
        info["review"]=dict(status="待核",actor=u.id,at=now(),basis="成交资料有变更，请重新核对") if changed else old_review
    if not hidden:
        o.inquiry_id=root(selected) if selected else None
        flow=dict(base=flow.get("base",o.channel),manual=True,choice=selected.id if selected else "")
    elif not flow:
        flow=dict(base=o.channel,choice=o.inquiry_id or "")
    if selected:flow["source"]=[selected.date,selected.platform,root(selected)]
    flow.update(verified=True,actor=u.id,at=now())
    info["flow"]=flow
    o.channel=channel
    o.category=category
    o.note=deals.pack(note,info)
    o.version+=1
    detail="保留原关联" if hidden else "关联询盘 "+selected.id if selected else "未关联询盘"
    trace(s,u,"运营核对成交",o.id,detail)
    return dict(id=o.id,version=o.version,message="成交已核对，签约业绩与回款不变")