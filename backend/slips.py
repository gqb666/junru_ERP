"""Sales chat reports. Confirmed documents are distinct from both sales and inquiry events."""
import json
import re
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import select

from .core import (ORDER_CHANNELS, Rule, can_sell, cents, check_version, choice, datestr, get,
                   in_team, rights, money, need, norm, only, require, trace, txt)
from .config import decrypt, encrypt, hash_body, serialize
from .models import Draft, User, Sale, uid
from . import shops

# Use a separate permanent document kind in the trial's existing encrypted document store.
# No TTL, no client access through /drafts and no mutable order references.
REGISTERED = 'deal_slip'
FIELDS = ('placed_on','lead_on','channel','store','category','product','address','amount','rate',
          'client_type','name','number','owner_id','note','lead_account')
ROW_FIELDS = FIELDS + shops.LINK_FIELDS
NO_NUMBER = {'未录','未录入','未填','未出','暂无','无','未开','待定','无单号','未有','未下单','待补','待补充','未提供','未生成','未登记','待补单号','-','—','/'}

def normalize_number(value):
    value=norm(value).upper()
    return '' if value in NO_NUMBER else value

def checked(s,row):
    only(row,ROW_FIELDS)
    result={}
    for key in ROW_FIELDS:
        result[key]=txt(row.get(key),'报单字段',1000 if key=='note' else 240,False)
    for key,label in [('name','客户名称'),('product','采购产品')]:
        need(result[key],"请补充"+label)
    result['placed_on']=datestr(result['placed_on'],'落单日期')
    if result['lead_on']:
        need(datestr(result['lead_on'],'信息获取日期')<=result['placed_on'],'信息获取日期晚于落单日期，请核对')
    result['amount']=money(cents(row.get('amount'),'成交金额',False))
    result['channel']=choice(result['channel'] or '待定',ORDER_CHANNELS,'获客渠道')
    result['category']=choice(result['category'] or '待核',('首购','复购','待核'),'购买类型')
    result['number']=normalize_number(result['number'])
    need(len(result['number'])<=100,'单号过长')
    if result['rate']:
        rate=norm(result['rate']).rstrip('%').strip()
        need(re.fullmatch(r'-?\d{1,3}(\.\d{1,4})?',rate) and -100<=Decimal(rate)<=100,
             "请核对预估利润率，20% 请填 20")
        result['rate']=rate
    if result['owner_id']:
        need(can_sell(get(s,User,result['owner_id'])),'请选择在岗销售，无法确认可以先留空')
    return result

def preview(row,month,notes):
    only(row,FIELDS)
    r={k:str(row.get(k) or '').strip() for k in FIELDS}
    r['number']=normalize_number(r['number'])
    if not r['channel']:r['channel']='待定'
    if not r['category']:r['category']='待核'
    if r['placed_on'] and r['placed_on'][:7]!=month:
        notes.append('将登记在 '+r['placed_on'][:7]+' 的成交表')
    return r,list(dict.fromkeys(notes))

def from_model(raw,month):
    from .extract import valid_date,read_amount,val
    r={k:val(raw,k,1000 if k=='note' else 240) for k in FIELDS if k!='owner_id'}
    for k in ('placed_on','lead_on'):
        r[k]=valid_date(r.get(k,''),[])
    if r.get('channel') not in ORDER_CHANNELS:r['channel']='待定'
    if r.get('category') not in ('首购','复购'):r['category']='待核'
    r['amount']=read_amount(r.get('amount',''))
    r['rate']=norm(r.get('rate')).rstrip('%')
    if r.get('store') in (r['channel'],'未录','待补','未指定','不详','-','待定'):
        r['store']=''
    return r

def listed(s):
    return s.scalars(select(Draft).filter_by(kind=REGISTERED,status='已登记').order_by(Draft.created_at.desc()))

def dedup_key(row):
    return tuple(re.sub(r'\s+','',norm(row.get(k))).casefold() for k in ('name','placed_on','amount','product','address','lead_on'))

def register(s,u,d,origin='manual'):
    require(u,'slip')
    only(d,('id','version','row','confirmed'))
    need(d.get('confirmed') is True,'请核对报单后再确认')
    row=checked(s,d.get('row'))
    if u.role in ("sales","leader"):
        from .trading import salesman
        row["owner_id"]=salesman(s,u,row["owner_id"] or u.id).id
    shops.validate(s,u,row)
    changed=bool(d.get('id'))
    if changed:
        doc=get(s,Draft,d['id'])
        need(doc.kind==REGISTERED and doc.status=='已登记' and (u.role!='ops' or doc.actor_id==u.id),
             '无权修改这条报单',403)
        original=json.loads(decrypt(doc.payload_enc))
        before=original["row"]
        need(in_team(u,before.get("owner_id"),original.get("team")),"无权修改这条报单",403)
        if "view_inquiries" not in rights(u) and before.get("store_inquiry_id") and all(
                row.get(k)==before.get(k) for k in ("store",*shops.INPUTS)):
            for k in shops.LINK_FIELDS:row[k]=before.get(k,"")
        check_version(doc,d.get('version'))
    else:
        doc=Draft(id=uid(),kind=REGISTERED,actor_id=u.id,origin=origin,model_name='',
                  status='已登记',request_key='slip:'+uid())
    need(not shops.retired(row["store"]) or changed and row["store"]==before.get("store"),"联营已停用，请选择在用店铺。")
    for other in listed(s):
        if other.id==doc.id:continue
        item=json.loads(decrypt(other.payload_enc))
        before=item['row']
        if row['number'] and row['number']==before['number']:
            raise Rule('该单号已登记，请在成交表查看原报单',409,'CONFLICT')
        if (not row['number'] or not before['number']) and dedup_key(row)==dedup_key(before):
            raise Rule('已有相同报单，如需补单号请打开原记录修改',409,'CONFLICT')
    team=get(s,User,row['owner_id']).team if row['owner_id'] else ''
    doc.payload_enc=encrypt(serialize(dict(row=row,team=team)))
    doc.fingerprint=hash_body(row)
    if changed:doc.version+=1
    else:s.add(doc)
    state="待补单号" if not row['number'] else "已登记"
    trace(s,u,"补充成交报单" if changed else "登记成交报单",doc.id,row['placed_on']+' · '+state)
    return dict(id=doc.id,date=row['placed_on'],status=state,
                message='成交报单已更新' if changed else '已录入成交表，'+('单号可稍后补' if not row['number']else '未新建订单'))

def create(s,u,row,origin):
    return register(s,u,dict(row=row,confirmed=True),origin)

def view(s,u):
    grants=rights(u)
    if 'view_slips' not in grants:return []
    data=[]
    for doc in listed(s):
        if u.role=='ops' and doc.actor_id!=u.id:continue
        item=json.loads(decrypt(doc.payload_enc))
        r=item['row']
        if "view_inquiries" not in grants:
            for k in shops.LINK_FIELDS:r.pop(k,None)
        team=item['team']
        if u.role in ('leader','sales') and (not r['owner_id'] or not in_team(u,r['owner_id'],team)):continue
        amount=cents(r['amount'])
        gross=int((Decimal(amount)*Decimal(r['rate'])/100).quantize(Decimal(1),rounding=ROUND_HALF_UP)) if r['rate'] else None
        data.append(dict(id=doc.id,version=doc.version,actor_id=doc.actor_id,team=team,created_at=doc.created_at,
                         origin=doc.origin,row=r,amount=amount,gross=gross,
                         status='待补单号' if not r['number'] else '待匹配'))
    numbers={r['row']['number'] for r in data if r['row']['number']}
    if numbers and {"view_orders","view_contracts"} & grants:
        matches={o.number:o for o in s.scalars(select(Sale).where(Sale.number.in_(numbers),Sale.status=='已审核'))}
        for entry in data:
            r=entry['row']
            order=matches.get(r['number'])
            if order and in_team(u,order.owner_id,order.team):
                entry['order_id']=order.id
                entry['status']='金额差异' if order.amount!=entry['amount'] else (
                    '人员差异' if r['owner_id'] and r['owner_id']!=order.owner_id else '同号同额')
            elif u.role=='ops' and r['number']:
                entry['status']='已登记'
    return data