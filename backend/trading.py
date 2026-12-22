from __future__ import annotations
from decimal import Decimal,ROUND_HALF_UP
from collections import defaultdict
from sqlalchemy import select,func
from .models import *
from .core import *
from . import shops
from .config import sign, hash_body, serialize

def salesman(s,u,owner,team=None):
    who=get(s,User,owner)
    need(can_sell(who),"请选择在岗销售")
    if team:need(who.team==team,"分组与跟进人员不一致")
    if u.role!="ops":need(in_team(u,who.id,who.team),"无法指定其他组的销售",403,"FORBIDDEN")
    return who

def by_owner(s,u,cls,key):
    item=get(s,cls,key)
    need(in_team(u,item.owner_id,item.team),"这条记录不在你的权限内",403,"FORBIDDEN")
    return item

def approval_target(s,u,key):
    # Use the same ownership boundary as the ledger, before reading status or version.
    row=get(s,Sale,key)
    need(in_team(u,row.owner_id,row.team),"找不到此记录，请刷新后再试",404,"NOT_FOUND")
    return row

def identify(s,platform,account,tag):
    hits=[]
    acct=norm(account).casefold()
    if acct not in ('','电话','未留','未知','微信','暂无','-','无'):
        hits=list(s.scalars(select(Inquiry).where(Inquiry.platform.in_(shops.variants(platform)),func.lower(Inquiry.account)==acct,
                Inquiry.status.in_(["有效","重复"])).order_by(Inquiry.date)))
    matches=list(s.scalars(select(Customer).where(Customer.phone_tag==tag))) if tag else []
    return hits,matches

def add_inquiry(s,u,d,origin):
    require(u,'inquiry')
    only(d,['date','account','platform','team','owner_id','phone'])
    on=datestr(d.get('date'),'询盘日期')
    account=txt(norm(d.get("account")),"用户 ID",128,False)
    enc,tag,mask=normalize_phone(d.get('phone'))
    need(account or tag,"用户 ID 与联系电话至少填写一项")
    platform=choice(d.get("platform"),shops.PLATFORMS,"获取平台")
    team=txt(d.get("team"),"分组",48)
    owner=salesman(s,u,d.get("owner_id"),team)
    hits,phones=identify(s,platform,account,tag)
    ambiguous=account.casefold() in ('','电话','微信','未留','未知','暂无','-','无')
    status,reason,first="有效","",None
    customer=None
    if hits:
        ref=hits[0]
        candidate=get(s,Customer,ref.customer_id)
        first=get(s,Inquiry,ref.first_id) if ref.first_id else ref
        if (len({x.customer_id for x in hits})>1 or (tag and candidate.phone_tag and candidate.phone_tag!=tag)
            or any(x.id!=candidate.id for x in phones) or on<first.date or first.status!="有效"):
            status,reason,first="待核","账号、电话或首次日期有冲突",None
        elif candidate.owner_id!=owner.id:
            status,reason,first="待核","已有其他负责人，请核对归属",None
        else:
            status,reason,customer="重复","同平台已核实的账号再次咨询",candidate
    elif phones:
        status,reason="待核","存在同号客户，请确认是否同一人"
    elif ambiguous:
        status,reason="待核","缺少有效平台账号"
    if not customer:
        customer=Customer(id=uid(),name=account or mask,owner_id=owner.id,team=team,source=shops.base(platform),
           acquired_on=on,phone_enc=enc,phone_tag=tag,phone_mask=mask,stage='待接收')
        s.add(customer);s.flush()
    item=Inquiry(id=uid(),date=on,platform=platform,account=account,owner_id=owner.id,team=team,created_by=u.id,
       assigned="待接收" if customer.stage=="待接收" else "已接收",
       phone_enc=enc,phone_tag=tag,phone_mask=mask,status=status,reason=reason,customer_id=customer.id,origin=origin,
       first_id=first.id if first else None,first_key=customer.id if status=='有效' else None)
    s.add(item)
    trace(s,u,"登记询盘",item.id,f"{platform} · {status} · 分配至{owner.name}")
    return {"id":item.id,"status":status,"customer_id":customer.id,"date":on,"message":"已分配给"+owner.name+"，"+status+"询盘"}

def review_inquiry(s,u,d):
    require(u,"inquiry_review")
    item=get(s,Inquiry,d.get("id"))
    need(u.role in ('owner','ops') or in_team(u,item.owner_id,item.team),"无权核对",403)
    if u.role=='ops':need(item.created_by==u.id,'无权核对他人录入的询盘',403)
    check_version(item,d.get('version'))
    status=choice(d.get('status'),('有效','重复','无效'),'判定结果')
    original=s.scalar(select(Inquiry.id).where(Inquiry.first_id==item.id))
    need(not original or status=='有效','请先核对关联的重复询盘，不能直接改变首询')
    basis=txt(d.get("reason"),"判定理由",240)
    if status=='重复':
        parent=get(s,Inquiry,d.get("first_id"))
        need(parent.id!=item.id and parent.status=="有效" and parent.date<=item.date,"请选择更早的有效首询")
        need(visible_inquiry(u,parent),"无权关联",403)
        need(parent.owner_id==item.owner_id or u.role=='owner',"跨销售人员的询盘需要超级管理员核对")
        item.first_id=parent.id
        # 不能合并或删除已有历史的企业。跨渠道先关联询盘，临时空档案可安全归位。
        if item.customer_id!=parent.customer_id and item.owner_id==parent.owner_id:
            prior=get(s,Customer,item.customer_id)
            used=any(s.scalar(select(cls.id).where(cls.customer_id==prior.id).limit(1)) for cls in (Sale,Follow,Budget))
            shared=s.scalar(select(Inquiry.id).where(Inquiry.customer_id==prior.id,Inquiry.id!=item.id))
            if not used and not shared and prior.stage=='待接收':
                prior.stage='已关联';prior.version+=1;item.customer_id=parent.customer_id
        if item.customer_id==parent.customer_id and item.owner_id==parent.owner_id:
            canonical=get(s,Customer,parent.customer_id)
            item.assigned="待接收" if canonical.stage=="待接收" else "已接收"
    else:
        if status=="有效" and item.first_id is not None:
            parent=get(s,Inquiry,item.first_id)
            if item.customer_id==parent.customer_id:
                old=get(s,Customer,item.customer_id)
                fresh=Customer(id=uid(),name=item.account or item.phone_mask,team=item.team,owner_id=item.owner_id,
                   phone_enc=item.phone_enc,phone_tag=item.phone_tag,phone_mask=item.phone_mask,source=shops.base(item.platform),acquired_on=item.date)
                s.add(fresh);s.flush();item.customer_id=fresh.id;item.assigned="待接收"
        item.first_id=None
    item.first_key=item.customer_id if status=="有效" else None
    item.status=status;item.reason=basis;item.version+=1
    trace(s,u,'复核询盘',item.id,status)
    return dict(id=item.id,message="判定结果已更新")

def mark_accepted(s,c):
    for i in s.scalars(select(Inquiry).where(Inquiry.customer_id==c.id,Inquiry.assigned=="待接收",Inquiry.owner_id==c.owner_id)):
        i.assigned="已接收";i.version+=1

def follow(s,u,d):
    require(u,'customer')
    c=by_owner(s,u,Customer,d.get("customer_id"))
    check_version(c,d.get("version"))
    if 'name' in d:c.name=txt(d['name'],"客户名称",140)
    if 'contact' in d:c.contact=txt(d['contact'],'联系人',64,False)
    if d.get('phone'):
        enc,tag,mask=normalize_phone(d['phone'])
        if tag!=c.phone_tag:
            trace(s,u,"更新联系电话",c.id,(c.phone_mask or "未留")+" → "+mask)
            c.phone_enc,c.phone_tag,c.phone_mask=enc,tag,mask
    if 'bucket' in d:c.bucket=choice(d['bucket'],BUCKETS,'预算分类')
    if 'next_on' in d:c.next_on=datestr(d["next_on"],"下次跟进日期") if d['next_on'] else None
    stage=choice(d.get('stage')or "待跟进",STAGES,'跟进状态')
    if stage=='已签约' and c.stage!='已签约':need(s.scalar(select(Sale.id).where(Sale.customer_id==c.id,Sale.status=='已审核')),'签约状态由通过审核的订单确定')
    content=txt(d.get('content'),'跟进内容',1000,False)
    need(content or c.stage=='待接收','请填写本次跟进内容')
    on=datestr(d.get('date') or day())
    latest=s.scalar(select(func.max(Follow.date)).where(Follow.customer_id==c.id))
    if not latest or latest<=on:c.stage=stage
    if c.stage=='待接收':c.stage='待跟进'
    s.add(Follow(customer_id=c.id,actor_id=u.id,date=on,content=content or "已接收客户",stage=c.stage))
    c.version+=1
    mark_accepted(s,c)
    trace(s,u,"新增跟进",c.id,c.stage)
    return {"id":c.id,"message":"跟进已保存"}

def transfer(s,u,d):
    require(u,"assign")
    c=by_owner(s,u,Customer,d.get("customer_id"));check_version(c,d.get("version"))
    who=salesman(s,u,d.get("owner_id"))
    need(who.id!=c.owner_id,"请选择其他跟进人")
    need(who.team==c.team or u.role=="owner","跨组移交须由超级管理员在双方确认后办理")
    if who.team!=c.team:need(d.get('agreed') is True,'请先取得转出组和接收组的确认')
    old=c.owner_id
    memo=txt(d.get('reason'),'移交原因',180)
    c.owner_id=who.id;c.team=who.team;c.stage='待接收';c.version+=1
    s.add(Follow(customer_id=c.id,actor_id=u.id,date=day(),stage="转派",content=get(s,User,old).name+' → '+who.name+' · '+memo))
    trace(s,u,"转派客户",c.id,old+' → '+who.id)
    return dict(id=c.id,message="已转派给"+who.name)

def save_budget(s,u,d):
    require(u,'budget')
    c=by_owner(s,u,Customer,d.get('customer_id'));month=period(d.get("month"))
    check_version(c,d.get("version"))
    record=s.scalar(select(Budget).filter_by(customer_id=c.id,owner_id=c.owner_id,month=month))
    if not record:
        record=Budget(id=uid(),customer_id=c.id,month=month,owner_id=c.owner_id)
        s.add(record)
    else:record.version+=1
    record.bucket=choice(d.get("bucket"),BUCKETS,'预算分类')
    if "customer" in rights(u):c.bucket=record.bucket
    c.version+=1
    for k in ('sales','cash'):
        setattr(record,k,None if d.get(k) in [None,''] else cents(d[k]))
    trace(s,u,"更新月度预算",record.id,month+" · "+record.bucket)
    return {"id":record.id,"message":"预算已更新"}

def save_goal(s,u,d):
    require(u,'plan')
    who=salesman(s,u,d.get("owner_id"));month=period(d.get('month'))
    g=s.scalar(select(Goal).filter_by(owner_id=who.id,month=month))
    if g:check_version(g,d.get("version"));g.version+=1
    else:
        need(not d.get('version'),"预算已发生变化，请刷新",409)
        g=Goal(id=uid(),owner_id=who.id,month=month);s.add(g)
    g.target=cents(d.get('target'))
    trace(s,u,"设置销售目标",g.id,month+' · '+who.id)
    return dict(id=g.id,message="目标已保存")

def allocate_exact(gross,net):
    # 逐行分摊，末行吸收尾差。前行不会分走超过剩余可分配的金额。
    total=sum(gross);left=net;out=[]
    for i,n in enumerate(gross):
        amount=left if i==len(gross)-1 else min(left,int((Decimal(n)*net/total).quantize(Decimal(1),rounding=ROUND_HALF_UP)))
        out.append(amount);left-=amount
    if out[-1]>gross[-1]:
        extra=out[-1]-gross[-1]
        for i in reversed(range(len(out)-1)):
            add=min(extra,gross[i]-out[i]);extra-=add;out[i]+=add;out[-1]-=add
    need(sum(out)==net and all(0<=b<=a for a,b in zip(gross,out)),'产品金额分配有误')
    return out

def new_sale(s,u,d,origin):
    require(u,'order')
    only(d,('number','customer_id','name','signed_on','unit','team','owner_id','channel','category','lines','amount','discount','payment_terms','note','inquiry_id','edit_id','version','deal'))
    who=salesman(s,u,d.get("owner_id") or u.id)
    num=txt(norm(d.get("number")).upper(),'合同编号',100)
    need(num[0] not in ('=','+','@'),"请核对合同编号")
    signed=datestr(d.get('signed_on'),'合同签订日')
    channel=choice(d.get("channel") or '待定',ORDER_CHANNELS,'来源渠道')
    if d.get("edit_id"):
        sale=by_owner(s,u,Sale,d['edit_id']);check_version(sale,d.get('version'))
        need(sale.status=="已退回" and sale.owner_id==who.id,"仅能重新提交已退回的订单")
        sale.version+=1
    else:sale=Sale(id=uid())
    same=s.scalar(select(Sale.id).where(Sale.number==num,Sale.id!=sale.id))
    need(not same,"该合同编号已登记。请核对原单后再操作",409,"CONFLICT")
    lines=d.get("lines")
    need(isinstance(lines,list) and 1<=len(lines)<=32,"请核对产品明细")
    gross=[]
    for line in lines:
        only(line,['product','amount'])
        choice(line.get("product"),PRODUCTS,"产品分类")
        gross.append(cents(line.get("amount"),"产品金额",False))
    disc=cents(d.get("discount") or "0","整单折扣")
    net=cents(d.get("amount"),"合同金额",False)
    need(sum(gross)-disc==net,"产品合计扣除折扣后，须等于合同金额")
    pieces=allocate_exact(gross,net)
    category=choice(d.get("category") or "待核",('首购','复购','待核'),"购买类型")
    if d.get('customer_id'):
        c=by_owner(s,u,Customer,d['customer_id'])
        need(c.owner_id==who.id and c.stage!='已关联',"客户与成交销售不匹配，请核对负责人")
    else:
        name=txt(d.get("name"),"客户名称",140)
        matches=s.scalars(select(Customer).where(Customer.owner_id==who.id,Customer.name==name,Customer.stage!='已关联')).all()
        need(not matches,"已有同名档案，请选择匹配客户，避免重复建档",409,"CONFLICT")
        c=Customer(id=uid(),name=name,source=channel,acquired_on=signed,owner_id=who.id,team=who.team,stage="已报价")
        s.add(c);s.flush()
    iq=d.get('inquiry_id') or None
    lead_date=None
    if iq:
        require(u,"view_inquiries")
        i=get(s,Inquiry,iq)
        need(visible_inquiry(u,i),"不能关联此询盘",403)
        lead_date=i.date
        need(i.customer_id==c.id and i.status=='有效' and shops.base(i.platform)==channel,"关联的首询、客户或主渠道不一致")
    if d.get("edit_id") and "view_inquiries" not in rights(u) and sale.customer_id==c.id and sale.channel==channel:
        iq=sale.inquiry_id
    sale.customer_id=c.id;sale.signed_on=signed;sale.number=num
    sale.unit=txt(d.get('unit') or c.name,'签约主体',140)
    sale.owner_id=who.id;sale.team=who.team
    sale.channel=channel;sale.category=category;sale.inquiry_id=iq
    sale.payment_terms=txt(d.get('payment_terms'),'付款方式',160,False)
    from .deals import clean_extra,pack,unpack
    if 'edit_contracts' not in rights(u):
        need(not d.get("deal"),"无权填写成交资料",403,"FORBIDDEN")
        extra=unpack(sale.note)[1] if d.get("edit_id") else {}
    else:extra=clean_extra(d.get('deal',{}),channel,lead_date,unpack(sale.note)[1].get('store') if d.get('edit_id') else None)
    sale.amount=net;sale.discount=disc;sale.note=pack(txt(d.get('note'),'备注',1000,False),extra)
    sale.status="待审核";sale.reviewed_at=None;sale.reviewed_by=None
    # Editing a returned fixture must not turn its initialization timestamp
    # into a genuine first entry by a member of staff.
    if not d.get("edit_id") or sale.origin!="sample":sale.origin=origin
    s.add(sale)
    if d.get("edit_id"):
        for line in s.scalars(select(Line).where(Line.sale_id==sale.id)):s.delete(line)
    s.flush()
    for no,line in enumerate(lines):
        s.add(Line(sale_id=sale.id,seq=no+1,product=line["product"],gross=gross[no],net=pieces[no]))
    trace(s,u,"重新提交订单" if d.get("edit_id")else "登记订单",sale.id,origin+" · 待审核")
    return {"id":sale.id,"message":"订单已登记，等待审核","date":signed,"status":"待审核"}

def review(s,u,d):
    require(u,"approve")
    o=approval_target(s,u,d.get("id"));check_version(o,d.get("version"))
    need(o.status=='待审核',"订单已处理，请刷新",409)
    good=choice(d.get("decision"),('approve','reject'),'审核结果')=='approve'
    o.review_note=txt(d.get("reason"),'退回原因',250,not good)
    if good:
        need(o.signed_on and o.amount==s.scalar(select(func.sum(Line.net)).where(Line.sale_id==o.id)),"合同金额与明细不符")
        c=get(s,Customer,o.customer_id)
        from .matching import on_approval
        on_approval(s,u,o,c)
        if c.owner_id==o.owner_id:
            c.stage="已签约";c.version+=1
            mark_accepted(s,c)
    o.status='已审核' if good else '已退回';o.reviewed_by=u.id;o.reviewed_at=now();o.version+=1
    trace(s,u,"通过订单" if good else "退回订单",o.id,o.signed_on[:7])
    return dict(id=o.id,message=("已同步到成交表，计入 "+o.signed_on[:7]+" 签约业绩") if good else "已退回修改")

def offline_customer(s,u,d):
    require(u,'customer')
    who=salesman(s,u,d.get("owner_id") or u.id)
    name=txt(d.get("name"),"客户名称",140)
    phone=normalize_phone(d.get("phone"))
    need(not s.scalar(select(Customer.id).where(Customer.owner_id==who.id,Customer.name==name,Customer.stage!='已关联')),
         "已有同名客户，请先核对原档案",409)
    item=Customer(id=uid(),name=name,owner_id=who.id,team=who.team,acquired_on=datestr(d.get("date")),
        contact=txt(d.get("contact"),"联系人",64,False),source="线下开发",phone_enc=phone[0],phone_tag=phone[1],phone_mask=phone[2],
        stage="待跟进",bucket=choice(d.get("bucket") or "待评估",BUCKETS,"预算分类"))
    s.add(item)
    trace(s,u,"线下客户建档",item.id,who.id)
    return dict(id=item.id,message="已建档，不计入线上询盘")

def reveal(s,u,d):
    if d.get('kind')=='inquiry':
        require(u,"view_inquiries")
        item=get(s,Inquiry,d.get("id"))
        need(u.role=="owner" or u.role=="ops" and item.created_by==u.id or
            u.role in ('leader','sales') and in_team(u,item.owner_id,item.team),"无权查看此号码",403)
    else:
        require(u,"customer")
        item=by_owner(s,u,Customer,d.get("id"))
    trace(s,u,'查看联系电话',item.id)
    return dict(phone=decrypt(item.phone_enc))
