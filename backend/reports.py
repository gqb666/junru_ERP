"""One authorized ledger feeds all three tabs, the assistant and the MCP gateway.
Output amounts are integer cents. No incoming aggregate is ever accepted as a write.
"""
from __future__ import annotations
from collections import defaultdict
from calendar import monthrange
from sqlalchemy import select
from .core import *
from .models import *
from . import db

def attrs(obj,fields):
    values={k:getattr(obj,k) for k in fields.split()}
    # Show a consistent label on both sites for the original seed display name.
    # Do not rewrite custom names, login names or historical records.
    if isinstance(obj,User) and obj.role=="owner" and values.get("name") in ("本机管理员","工作区负责人"):
        values["name"]=ROLES["owner"]
    return values

def month_end(month):
    return month+"-"+str(monthrange(*map(int,month.split('-')))[1])

def month_shift(month,n):
    y,m=map(int,month.split('-'))
    years,mo=divmod(m-1+n,12)
    return f'{y+years:04d}-{mo+1:02d}'

def add_optional(row,key,n):
    if n is not None:row[key]=(row[key] or 0)+n

def empty():
    return dict(sales=0,cash=0,prior_cash=0,advance_cash=0,signed_collected=0,due=0,pending=0,pending_amount=0,approved=0,
        target=None,cash_budget=None,sales_budget=None,products={k:0 for k in PRODUCTS},changes=0,overpaid=0,
        inquiries=0,effective=0,duplicates=0,invalid=0,uncertain=0,converted=0,repeat=0,
        net_received=0,unassigned=0,allocated=0)

def summarize(data,month,owner="",team="",channel="",breakdown=False):
    overall=empty()
    per_customer={};per_owner={};per_channel={}
    users={i["id"]:i for i in data['users']}
    def include(o,t,ch):
        return (not owner or o==owner) and (not team or t==team) and (not channel or channel==ch)
    def rows(o,t,ch="",c=""):
        if not include(o,t,ch):return []
        result=[overall]
        if breakdown:
            if o not in per_owner:per_owner[o]=dict(owner_id=o,team=t,**empty())
            result.append(per_owner[o])
            if c:
                if c not in per_customer:per_customer[c]=dict(customer_id=c,owner_id=o,team=t,bucket=None,**empty())
                result.append(per_customer[c])
            if ch:
                if ch not in per_channel:per_channel[ch]=dict(channel=ch,**empty())
                result.append(per_channel[ch])
        return result
    for b in data['goals']+data['budgets']:
        if b['month']!=month:continue
        who=b['owner_id']
        for r in rows(who,users.get(who,{}).get("team",""),c=b.get("customer_id","")):
            if 'target' in b:add_optional(r,"target",b['target'])
            else:
                add_optional(r,"sales_budget",b['sales'])
                add_optional(r,"cash_budget",b['cash'])
                if "customer_id" in r:r["bucket"]=b["bucket"]
    settled=set()
    for o in data["orders"]:
        signed=o["signed_on"][:7]
        approved=o['status']=='已审核'
        belongs=signed==month
        if approved and signed<=month and o.get('inquiry_id'):settled.add(o['inquiry_id'])
        cash,paid=0,0
        for a in o['payments']:
            if a['posted_on'][:7]==month:cash+=a['amount']
            if a['posted_on'][:7]<=month:paid+=a['amount']
        net=o['amount']+sum(i['amount'] for i in o["changes"] if i['effective_on'][:7]<=month)
        due=net-paid if approved and signed<=month else 0
        changes=[a for a in o['changes'] if a['effective_on'][:7]==month]
        if not (belongs or changes or cash or due):continue
        for r in rows(o['owner_id'],o['team'],o.get('channel',''),o['customer_id']):
            if belongs and o["status"]=="待审核":
                r["pending"]+=1;r["pending_amount"]+=o['amount']
            if not approved:continue
            if belongs:
                r['sales']+=o['amount'];r['approved']+=1
                if o.get('category')=='复购':r['repeat']+=1
                r['signed_collected']+=paid
                for line in o['lines']:r['products'][line["product"]]+=line['net']
            for adj in changes:
                r["sales"]+=adj['amount'];r['changes']+=adj['amount']
                for line in adj["lines"]:r['products'][line["product"]]+=line['net']
            r['cash']+=cash
            if signed<month:r['prior_cash']+=cash
            elif signed>month:r['advance_cash']+=cash
            r["due"]+=max(due,0)
            r["overpaid"]+=max(-due,0)
    for i in data['inquiries']:
        if i["date"][:7]!=month:continue
        for r in rows(i['owner_id'],i['team'],i["platform"]):
            r['inquiries']+=1
            r[{'有效':'effective','重复':'duplicates','待核':'uncertain','无效':'invalid'}[i["status"]]]+=1
            if i['status']=='有效' and (i['id'] in settled or i.get('conversion') and i['conversion'][:7]<=month):
                r["converted"]+=1
    if not (owner or team or channel):
        for p in data["payments"]:
            if p["posted_on"][:7]==month:
                overall['net_received']+=p['amount']
                overall['allocated']+=sum(a['amount'] for a in p["splits"])
        overall["unassigned"]=overall["net_received"]-overall["allocated"]
    return dict(month=month,totals=overall,details=list(per_customer.values()),people=list(per_owner.values()),
        channels=sorted(per_channel.values(),key=lambda x:(-x["sales"],-x["inquiries"])))

def ledger(s,u,users,month):
    grants=rights(u)
    full='view_cash' in grants
    sales=bool({'report','overview','view_orders','view_contracts','view_approval'} & grants)
    ops=u.role=='ops'
    result=dict(users=users,customers=[],inquiries=[],orders=[],payments=[],budgets=[],goals=[],follows=[],conversions=[])
    if not (sales or grants.intersection({"view_cash","view_inquiries","view_clients","view_plan"})):return result
    own=lambda o:in_team(u,o.owner_id,o.team)
    scal=lambda cls:s.scalars(select(cls))
    from . import shops
    if 'view_inquiries' in grants:
        result['inquiries']=[attrs(i,'id version account platform date team owner_id phone_mask status reason assigned first_id customer_id origin created_by')
            for i in s.scalars(select(Inquiry).order_by(Inquiry.date.desc(),Inquiry.created_at.desc(),Inquiry.id.desc()))
            if visible_inquiry(u,i)]
        for inquiry in result['inquiries']:
            source=inquiry['platform']
            inquiry.update(platform=shops.base(source),store=shops.detail(source))
        if ops and not sales:
            converted={}
            visible_leads={i['id']:i for i in result['inquiries'] if i['status']=='有效'}
            for iid,dt,kind,owner,cid,oid in s.execute(select(Sale.inquiry_id,Sale.signed_on,Sale.category,Sale.owner_id,Sale.customer_id,Sale.id)
                    .where(Sale.status=='已审核',Sale.inquiry_id.in_(list(visible_leads))).order_by(Sale.signed_on.desc())):
                converted[iid]=min(dt,converted.get(iid,dt))
                result['conversions'].append(dict(id=oid,inquiry_id=iid,signed_on=dt,category=kind,owner_id=owner))
            for i in result['inquiries']:i["conversion"]=converted.get(i["id"])
    if not (sales or grants.intersection({"view_cash","view_clients","view_plan"})):return result
    customers={i.id:i for i in scal(Customer) if i.stage!='已关联'}
    visible={c.id for c in customers.values() if own(c)}
    result['customers']=[attrs(c,"id version name team owner_id contact phone_mask source acquired_on stage bucket next_on note")
        for c in customers.values() if c.id in visible]
    if "view_clients" in grants:
        result['follows']=[attrs(f,'id customer_id actor_id date stage content created_at') for f in
            s.scalars(select(Follow).order_by(Follow.date.desc(),Follow.created_at.desc())) if f.customer_id in visible]
    if "view_plan" in grants:
        user_map={i['id']:i for i in users}
        plan=lambda b:in_team(u,b.owner_id,user_map.get(b.owner_id,{}).get('team',''))
        result["goals"]=[attrs(i,"id version owner_id month target") for i in scal(Goal) if 'view_goals' in grants and plan(i)]
        result["budgets"]=[attrs(i,"id version owner_id month customer_id bucket sales cash") for i in scal(Budget) if 'view_budgets' in grants and plan(i)]
    if not sales and not full:return result
    orders={}
    for o in s.scalars(select(Sale).order_by(Sale.signed_on.desc(),Sale.created_at.desc(),Sale.id.desc())):
        if not own(o) or not sales and o.status!='已审核':continue
        d=attrs(o,"id version number customer_id signed_on unit payment_terms owner_id team amount discount status")
        if "view_orders" in grants and o.origin!="sample":d["entered_at"]=o.created_at
        if sales:d.update(attrs(o,"note channel inquiry_id category reviewed_by reviewed_at review_note origin"))
        d.update(name=customers[o.customer_id].name if o.customer_id in visible else o.unit,lines=[],payments=[],changes=[])
        orders[o.id]=d
    result['orders']=list(orders.values())
    for line in s.scalars(select(Line).order_by(Line.seq)):
        if line.sale_id in orders:orders[line.sale_id]["lines"].append(attrs(line,'product gross net'))
    for a in s.scalars(select(Change).order_by(Change.effective_on)):
        if a.sale_id in orders:orders[a.sale_id]["changes"].append(attrs(a,'id amount effective_on actor_id reason lines'))
    from .finance import allowed_receipts
    allowed=allowed_receipts(s,u) if full else set()
    payments={}
    for p in s.scalars(select(Payment).order_by(Payment.posted_on.desc(),Payment.created_at.desc())):
        payments[p.id]=dict(**attrs(p,"id version number posted_on payer amount actor_id original_id note"),splits=[],refunds=[])
    for a in scal(Allocation):
        p=payments[a.payment_id]
        if a.sale_id in orders:
            o=orders[a.sale_id]
            child=dict(posted_on=p['posted_on'],amount=a.amount)
            if full and (allowed is None or p["id"] in allowed):child.update(payment_id=p['id'],number=p['number'])
            o['payments'].append(child)
            if full:p['splits'].append(dict(sale_id=a.sale_id,amount=a.amount))
    if full:
        for p in payments.values():
            if p['original_id']:payments[p['original_id']]['refunds'].append(p['id'])
        for p in payments.values():
            p['available']=0;p['refundable']=0
            if p['amount']>0:
                related=[p]+[payments[k] for k in p['refunds']]
                p["refundable"]=sum(i["amount"]for i in related)
                p["available"]=p['refundable']-sum(a["amount"] for i in related for a in i['splits'])
        result['payments']=[p for p in payments.values() if allowed is None or p["id"] in allowed]
    from .deals import enrich
    from .matching import History
    leads={i['id']:i for i in result['inquiries']}
    # The attribution used for totals must agree even for users without the contract tab.
    history=History(s) if sales and any(o["status"]=="已审核" for o in orders.values()) else None
    for d in orders.values():
        if sales:
            enrich(d,leads,month,history=history,customer=customers.get(d["customer_id"]),user=u,grants=grants)
            if d.get("inquiry_id") not in leads:d["inquiry_id"]=None
            if ops and d["status"]=="已审核" and d["inquiry_id"]:
                i=leads[d["inquiry_id"]]
                if i["status"]=="有效":
                    i["conversion"]=min(i.get("conversion",d["signed_on"]),d["signed_on"])
                    result["conversions"].append({k:d[k] for k in ("id","inquiry_id","signed_on","category","owner_id")})
        d['payments'].sort(key=lambda x:x['posted_on'],reverse=True)
        d['paid']=sum(p['amount']for p in d['payments'])
        d['current']=d['amount']+sum(a['amount']for a in d['changes'])
        d['open']=max(0,d['current']-d['paid']) if d['status']=='已审核' else None
        end=sum(p['amount']for p in d['payments'] if p['posted_on'][:7]<=month)
        val=d['amount']+sum(a['amount']for a in d['changes'] if a['effective_on'][:7]<=month)
        d['paid_end']=end
        d['due_end']=max(0,val-end) if d['status']=='已审核' and d["signed_on"][:7]<=month else None
    return result

def roster(s,u):
    admin='admin' in rights(u);roster=[]
    for member in s.scalars(select(User).order_by(User.created_at,User.id)):
        if not (admin or member.id==u.id or can_sell(member) or member.role in ('leader','sales')):continue
        d=attrs(member,'id name team department_id enabled role')
        if admin:d.update(**attrs(member,'version username must_change'),can_login=bool(member.pw_hash))
        roster.append(d)
    return roster

def cash_balances(payments,month):
    """Movement is assigned to the actual posting date. Later refunds must not rewrite prior balances."""
    by_id={p["id"]:p for p in payments}
    opening=movement=closing=latest=count=current_count=0
    for payment in payments:
        if payment["original_id"]:continue
        first=change=0
        for item in [payment]+[by_id[k] for k in payment["refunds"] if k in by_id]:
            amount=item["amount"]-sum(split["amount"] for split in item["splits"])
            if item["posted_on"][:7]<month:first+=amount
            elif item["posted_on"][:7]==month:change+=amount
        end=first+change
        payment.update(opening_available=first,unassigned_change=change,closing_available=end)
        opening+=first;movement+=change;closing+=end;latest+=payment["available"]
        count+=int(end>0);current_count+=int(payment["available"]>0)
    return dict(month=month,opening=opening,movement=movement,closing=closing,closing_count=count,
                current=latest,current_count=current_count)

def get_view(s,u,month,owner="",team="",channel=""):
    period(month)
    users=roster(s,u)
    data=ledger(s,u,users,month)
    result=summarize(data,month,owner,team,channel,True)
    if "view_cash" in rights(u):result["cash_balance"]=cash_balances(data["payments"],month)
    levels=access(u)
    result['trend']=[]
    if levels['manager']!='hidden' or levels['insights']!='hidden':
        result['trend']=[summarize(data,month_shift(month,n),owner,team,channel)['totals']|{'month':month_shift(month,n)} for n in range(-5,1)]
    return project(u,data|result)

def project(u,data):
    """Filter after aggregation so a summary grant never grants the underlying tables."""
    grants=rights(u)
    levels=access(u)
    report="report" in grants or "overview" in grants
    aggregate=levels["manager"]!="hidden" or "overview" in grants
    if not aggregate:data.update(people=[],channels=[],trend=[])
    elif levels['manager']=='hidden' and 'view_goals' not in grants:data['people']=[]
    if levels["details"]=="hidden":data["details"]=[]
    if not report:
        data["trend"]=[]
        keep=set()
        if "view_cash" in grants:keep.update(("net_received","allocated","unassigned"))
        if "view_inquiries" in grants:keep.update(("inquiries","effective","duplicates","invalid","uncertain","converted"))
        if "view_approval" in grants:keep.update(("pending","pending_amount","approved"))
        if "view_goals" in grants:keep.add("target")
        if "view_budgets" in grants:keep.update(("cash_budget","sales_budget"))
        data["totals"]={**empty(),**{k:data["totals"][k] for k in keep}}
    # Only expose a reference when a visible row or an enabled form needs it.
    refs={r["customer_id"] for r in data["details"]+data["budgets"]}
    data["customer_refs"]=[]
    for c in data["customers"]:
        if c["id"] in refs or {"order","budget"} & grants:
            ref={k:c[k] for k in ("id","name","owner_id","team")}
            if "budget" in grants:ref.update(bucket=c["bucket"],version=c["version"])
            data["customer_refs"].append(ref)
    if "view_clients" not in grants:data.update(customers=[],follows=[])
    if "view_slips" not in grants:data["conversions"]=[]
    orders=data["orders"]
    data.update(orders=[],review_orders=[],cash_orders=[],contract_orders=[])
    for o in orders:
        approved=o["status"]=="已审核"
        if approved and "view_cash" in grants:
            data["cash_orders"].append({k:o[k] for k in (
                "id","number","unit","signed_on","status","name","open","amount","current","paid","owner_id","team","customer_id")})
        if approved and "view_contracts" in grants:
            contract={k:o[k] for k in ("id","version","customer_id","number","name","unit","signed_on","channel","category",
                                        "owner_id","team","status","amount","lines","deal")}
            if "view_inquiries" in grants and o.get('inquiry_id'):contract['inquiry_id']=o['inquiry_id']
            contract["changes"]=[dict(amount=x["amount"],effective_on=x["effective_on"]) for x in o["changes"]]
            data["contract_orders"].append(contract)
        if "view_inquiries" not in grants:o.pop("inquiry_id",None)
        if "view_contracts" not in grants:o.pop("deal",None)
        o["payments"]=[p for p in o["payments"] if p.get("payment_id")]
        if "view_orders" in grants:data["orders"].append(o)
        if "view_approval" in grants:data["review_orders"].append(o)
    return data
