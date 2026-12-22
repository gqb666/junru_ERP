"""All monetary entries are append-only. An unassigned balance stays with the receipt."""
from __future__ import annotations
from collections import defaultdict
from sqlalchemy import select,func
from .core import *
from .models import *
from .trading import allocate_exact,by_owner,approval_target

def allowed_receipts(s,u):
    """A sale outside the user's scope hides the entire shared receipt and its refunds."""
    if u.role not in ("sales","leader"):return None
    roots={p.id:p.original_id or p.id for p in s.scalars(select(Payment))}
    allowed={p.id for p in s.scalars(select(Payment)) if not p.original_id and p.actor_id==u.id}
    blocked=set()
    for payment,owner,team in s.execute(select(Allocation.payment_id,Sale.owner_id,Sale.team).join(Sale,Allocation.sale_id==Sale.id)):
        (allowed if in_team(u,owner,team) else blocked).add(roots[payment])
    return {pid for pid,root in roots.items() if root in allowed-blocked}

def check_receipt(s,u,key):
    allowed=allowed_receipts(s,u)
    need(allowed is None or isinstance(key,str) and key in allowed,"没有权限处理该流水",403,"FORBIDDEN")

def balance(s,p):
    available=p.amount
    applied=defaultdict(int)
    refunds=list(s.scalars(select(Payment).where(Payment.original_id==p.id)))
    available+=sum(r.amount for r in refunds)
    for a in s.scalars(select(Allocation).where(Allocation.payment_id.in_([p.id]+[r.id for r in refunds]))):
        available-=a.amount
        applied[a.sale_id]+=a.amount
    return available,applied

def save_splits(s,u,p,splits):
    need(isinstance(splits,list) and len(splits)<=64,'请核对分配明细')
    src=get(s,Payment,p.original_id) if p.original_id else p
    available,applied=balance(s,src)
    total=0;used=set()
    for i in splits:
        only(i,('sale_id','amount'))
        o=by_owner(s,u,Sale,i.get('sale_id'))
        need(o.status=='已审核','只能分配至已审核订单')
        need(o.id not in used,'同一笔合同在本次只能选一次')
        used.add(o.id)
        n=cents(i.get('amount'),'分配金额',False)
        if p.original_id:
            need(n<=applied[o.id],'退款分摊超过该笔原收款已分配的余额')
        else:
            net=o.amount+(s.scalar(select(func.sum(Change.amount)).filter_by(sale_id=o.id)) or 0)
            paid=s.scalar(select(func.sum(Allocation.amount)).filter_by(sale_id=o.id)) or 0
            need(paid+n<=net,'分配金额超过合同未收，请将多收部分留在待分配')
        total+=n
        s.add(Allocation(payment_id=p.id,actor_id=u.id,sale_id=o.id,amount=-n if p.original_id else n))
    if p.original_id:
        # The refund is already visible in balance, selected offsets are not flushed yet.
        need(total<=-p.amount and available+total>=0,'未分配余额不足，请先指定退款对应的原合同及金额')
    else:need(total<=available,'分配金额超过这笔流水的可用余额')
    return total

def receipt(s,u,d):
    require(u,'receipt')
    only(d,('number','payer','posted_on','original_id','amount','note','splits'))
    num=txt(norm(d.get('number')).upper(),'流水号',100)
    need(not s.scalar(select(Payment.id).filter_by(number=num)),'流水号已登记，请查看原流水',409,'CONFLICT')
    amount=cents(d.get('amount'),'收退款金额',False)
    on=datestr(d.get('posted_on'),'到账日期')
    ref=d.get('original_id') or None
    if ref:
        check_receipt(s,u,ref)
        src=get(s,Payment,ref)
        need(src.amount>0 and on>=src.posted_on,'请核对原收款和退款日期')
        available,applied=balance(s,src)
        need(amount<=available+sum(applied.values()),"退款超过原流水可退金额")
        amount=-amount
    note=txt(d.get("note"),"退款原因" if ref else "备注",300,bool(ref))
    p=Payment(id=uid(),number=num,posted_on=on,payer=txt(d.get('payer'),'付款方',140),amount=amount,
        actor_id=u.id,original_id=ref,note=note)
    s.add(p);s.flush()
    total=save_splits(s,u,p,d.get('splits',[]))
    if ref:src.version+=1
    trace(s,u,'登记退款' if ref else '登记到账',p.id,on+' · '+money(amount))
    return dict(id=p.id,message='已登记退款' if ref else ('到账已分配' if total==amount else '已登记，剩余 ¥'+money(amount-total)+' 待分配'),date=on)

def allocate(s,u,d):
    require(u,'receipt')
    check_receipt(s,u,d.get('id'))
    p=get(s,Payment,d.get('id'));check_version(p,d.get('version'))
    need(p.amount>0 and d.get('splits'),'请选择待分配收款和合同')
    n=save_splits(s,u,p,d['splits'])
    p.version+=1
    trace(s,u,'分配流水',p.id,money(n))
    return dict(id=p.id,message='已分配 ¥'+money(n)+'，计入原到账月')

def change_sale(s,u,d):
    require(u,"approve")
    o=approval_target(s,u,d.get("id"));check_version(o,d.get("version"))
    need(o.status=='已审核','请选择已审核的订单')
    on=datestr(d.get('effective_on'),'调整生效日')
    amount=cents(d.get('amount'),'调整金额',False)
    direction=choice(d.get('direction'),('增加','减少'),'调整方向')
    why=txt(d.get('reason'),'调整依据',300)
    products=defaultdict(int)
    for line in s.scalars(select(Line).filter_by(sale_id=o.id).order_by(Line.seq)):
        products[line.product]+=line.net
    need(on>=o.signed_on,"生效日不能早于签约日")
    for item in s.scalars(select(Change).filter_by(sale_id=o.id)):
        need(item.effective_on<=on,"生效日不能早于上次调整")
        for line in item.lines:products[line['product']]+=line['net']
    bal=sum(products.values())
    need(bal>0,"本单净额已经为 0")
    if direction=='减少':
        need(amount<=bal,'不能冲减超过合同当前净额')
        delta=[-x for x in allocate_exact(list(products.values()),amount)]
        amount=-amount
    else:
        multiples,remainder=divmod(amount,bal)
        delta=[n*multiples+x for n,x in zip(products.values(),allocate_exact(list(products.values()),remainder))]
    change=Change(id=uid(),sale_id=o.id,effective_on=on,reason=why,amount=amount,actor_id=u.id,
                  lines=[{"product":k,"net":v} for k,v in zip(products,delta)])
    s.add(change);o.version+=1
    trace(s,u,'审核合同调整',o.id,on+' · '+money(amount))
    return dict(id=change.id,date=on,message='已计入调整生效月，原合同及回款保留')