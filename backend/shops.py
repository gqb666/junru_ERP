"""Store attribution from visible, previously confirmed inquiry facts. No text or model calls."""
from __future__ import annotations

from sqlalchemy import select
from .core import (CHANNELS, ORDER_CHANNELS, check_version, choice, datestr, get,
                   need, norm, only, require, trace, txt, rights, visible_inquiry)
from .deals import STORES
from .store_sources import PROGRAMS,parent,retired
from .models import Customer, Inquiry, User

# Use the original six-column intake format. A platform value is either the channel
# or a specifically selected shop from the same catalogue. Sales always use the channel.
FAMILY = {shop:channel for channel in CHANNELS for shop in STORES.get(channel,[]) if shop not in CHANNELS}
PLATFORMS = (*CHANNELS,*FAMILY)
# Old source keys remain searchable for deduplication, never offered for new entries.
FAMILY.update({k:"1688" for k in PROGRAMS})
LINK_FIELDS = ('store_inquiry_id','store_origin')
INPUTS = ('name','channel','lead_on','placed_on','owner_id','lead_account')

def base(value):
    return FAMILY.get(value,value)

def detail(value):
    return value if value in FAMILY else ''

def variants(value):
    channel=base(value)
    return [channel]+[shop for shop,parent in FAMILY.items() if parent==channel]

def change(s,u,d):
    require(u,'inquiry_review')
    only(d,('id','version','store'))
    i=get(s,Inquiry,d.get('id'))
    need(visible_inquiry(u,i),
         "无权修改该询盘的店铺",403)
    check_version(i,d.get('version'))
    source=base(i.platform)
    shop=txt(d.get('store'),'询盘店铺',64,False)
    need(not retired(shop) or shop==i.platform,"联营已停用，请核对在用店铺。")
    need(not shop or FAMILY.get(shop)==source,"店铺与原询盘的获取平台不一致")
    before=i.platform
    i.platform=shop or source
    if before!=i.platform:
        i.version+=1
        trace(s,u,'更新询盘店铺',i.id,before+' → '+i.platform)
    return dict(id=i.id,version=i.version,message="询盘店铺已保存")

def identity(value):
    normalized=''.join(norm(value).casefold().split())
    if normalized in ('','-','未知','无','待定','暂无','未留','电话','微信','公司','客户','个人','未填写'):
        return ''
    return normalized

def candidates(s,u,d):
    """Never infer a shop from a platform, date, salesperson or loose company substring alone."""
    require(u,'slip')
    require(u,'view_inquiries')
    only(d,INPUTS)
    name=identity(txt(d.get('name'),'客户名称',240,False))
    account=identity(txt(d.get('lead_account'),'平台用户 ID',128,False))
    channel=choice(d.get('channel') or '待定',ORDER_CHANNELS,'获客渠道')
    lead=datestr(d['lead_on']) if d.get('lead_on') else ''
    placed=datestr(d['placed_on']) if d.get('placed_on') else ''
    owner=txt(d.get('owner_id'),'报单销售',48,False)
    empty=dict(matches=[],auto_id='',generic=False)
    if channel=='线下开发' or not (name or account):return empty
    q=(select(Inquiry.id,Inquiry.date,Inquiry.owner_id,Inquiry.status,Inquiry.account,
              Inquiry.platform,Inquiry.first_id,Customer.name.label("customer_name"),User.name.label("seller"))
       .join(Customer,Customer.id==Inquiry.customer_id).join(User,User.id==Inquiry.owner_id)
       .where(Inquiry.status.in_(('有效','重复')),Customer.stage!='已关联'))
    def scoped(query):
        if u.role=='ops':return query.where(Inquiry.created_by==u.id)
        if u.role=='sales':return query.where(Inquiry.owner_id==u.id)
        if u.role=='leader':return query.where(Inquiry.team==u.team)
        return query
    q=scoped(q)
    if channel!='待定':q=q.where(Inquiry.platform.in_(variants(channel)))
    if placed:q=q.where(Inquiry.date<=placed)
    # The same company may have several purchasers. An optional account narrows
    # the candidate set, but we never send historical rows to the model.
    if account:q=q.where(Inquiry.account!='')
    rows=s.execute(q).all()
    if not rows:return empty
    valid_ids={i.id for i in rows if i.status=='有效'}
    parents={i.first_id for i in rows if i.first_id and i.first_id not in valid_ids}
    if parents:
        parent_check=select(Inquiry.id).where(Inquiry.id.in_(parents),Inquiry.status=='有效')
        parent_check=scoped(parent_check)
        valid_ids.update(s.scalars(parent_check))
    possible=[];same_day=[];missing=[]
    for i in rows:
        if i.status=='重复' and i.first_id not in valid_ids:continue
        if account and identity(i.account)!=account:continue
        same=bool(name and name in (identity(i.customer_name),identity(i.account)))
        # Anonymous platform handles are common on initial inquiries. Date-only matches
        # require an operator's deliberate choice and never compete with a verified name.
        provisional=not (same or account)
        if provisional and not (lead and lead==i.date and channel in CHANNELS):continue
        store=parent(detail(i.platform))
        if not store:
            if not provisional:
                missing.append(dict(id=i.id,platform=base(i.platform),date=i.date,seller=i.seller))
            continue
        score=(bool(lead and lead==i.date),bool(owner and i.owner_id==owner),i.status=='有效',i.date,i.id)
        (same_day if provisional else possible).append((score,dict(id=i.id,store=store,platform=base(i.platform),date=i.date,
                             seller=i.seller,owner_id=i.owner_id,status=i.status,account=i.account)))
    # Retain one source reference per distinct shop, preferring an exact acquisition
    # date, then the named seller, then a verified first inquiry, then recency.
    choices={}
    for _,rec in sorted(possible,key=lambda item:item[0],reverse=True):
        choices.setdefault(rec['store'],rec)
    matches=list(choices.values())
    missing.sort(key=lambda item:(item['date']==lead,item['date'],item['id']),reverse=True)
    suggestions=[] if matches or missing else [r for _,r in sorted(same_day,key=lambda p:p[0],reverse=True)]
    return dict(matches=matches,auto_id=matches[0]['id'] if len(matches)==1 else '',generic=bool(missing),
                suggestions=suggestions,missing=missing[:3] if not matches else [])

def find(s,u,row):
    if "view_inquiries" not in rights(u):
        return dict(matches=[],auto_id='',generic=False,suggestions=[],missing=[])
    return candidates(s,u,{k:row.get(k) for k in INPUTS})

def populate(s,u,row):
    """Refresh an unconfirmed draft, including drafts created before this feature."""
    if not {"slip","view_inquiries"} <= rights(u):
        if "view_inquiries" not in rights(u):
            for field in LINK_FIELDS:row.pop(field,None)
        return
    if row.get('store_origin')=='skip':return
    if row.get('store') and row.get('store')==row.get('channel'):row['store']=''
    if row.get('store') and not row.get('store_inquiry_id'):return
    result=find(s,u,row)
    key=row.get('store_inquiry_id')
    if row.get('store_origin')=='chosen' and any(m['id']==key and m['store']==row['store'] for m in result['matches']+result.get('suggestions',[])):
        return
    if key:row.update(store='',store_inquiry_id='',store_origin='')
    if result['auto_id']:
        row.update(store=result['matches'][0]['store'],store_inquiry_id=result['auto_id'],store_origin='auto')

def validate(s,u,row):
    """Recheck every referenced inquiry with the actor's current rights at confirmation."""
    key=row.get('store_inquiry_id')
    origin=row.get('store_origin','')
    need(origin in ('','auto','chosen','skip'),'店铺来源无效')
    if not key and origin=='' and row['store']:return
    if origin=='skip':
        need(not key and not row['store'],'暂不关联时请清空来源')
        return
    lookup=find(s,u,row)
    if key:
        choices=lookup['matches']+lookup.get('suggestions',[])
        need(origin in ('auto','chosen') and any(m['id']==key and m['store']==row['store'] for m in choices),
             "原询盘已变更，请重新核对店铺",409,'STALE_VERSION')
        if origin=='auto':
            need(lookup['auto_id']==key,'历史询盘有变化，请重新选择店铺',409,'STALE_VERSION')
    else:
        need(not origin,'请重新核对店铺来源')
        need(not lookup['matches'],'有匹配的历史询盘，请确认店铺或选择暂不关联',409,'SHOP_REQUIRED')