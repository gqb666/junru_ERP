"""Fixture-only bootstrap for the new jr2_ namespace."""
import json
from .models import *
from .config import ROOT, TRIAL, sign
from .core import cents

def initialize(s):
    s.add(Workspace(id="main",options={"name":"金城二部","trial":TRIAL,"show_month":"2027-09" if TRIAL else ""}))
    for id_,name in [('sales','金城二部'),('ops','运营部'),('finance','财务部'),('management','管理部')]:
        s.add(Department(id=id_,name=name))
    s.flush()
    staff=[('U0','owner','本机管理员','management','管理组','owner'),
           ('S01','linxiao','林晓','sales','一组','sales'),('S02','fangqing','方晴','sales','二组','sales'),
           ('S03','zhouyang','周扬','sales','一组','sales'),('P01','zhouning','周宁','ops','运营组','ops'),
           ('F01','chenjia','陈佳','finance','财务组','finance'),('L01','xujingli','徐经理','sales','一组','leader'),
           ('B01','aizong','艾总','management','管理组','manager')]
    for i,username,name,dep,team,role in (staff if TRIAL else staff[:1]):
        s.add(User(id=i,name=name,username=username,department_id=dep,team=team,role=role))
    s.add(Policy(id='default',scope='global',scope_id='all',mode='unconfigured',model='未配置模型',quota=0))
    s.add(Audit(actor_id="U0",event="初始化工作区",detail="独立测试数据" if TRIAL else "空工作区"))
    s.flush()
    if not TRIAL:return
    fixture=json.loads((ROOT/'fixtures/cases.json').read_text(encoding='utf8'))['scenarios']['prototype']
    ev=fixture['events']
    for month,p in fixture['targets'].items():
        s.add(Goal(month=month,owner_id="S01",target=cents(p['sales'])))
    actors={'P01':('C03','江海工采'),'P02':('C09','星源采购'),'P03':('C10','北辰设备部'),'P04':('C08','云川工采'),
           'P05':('C11','智辰工程'),'P06':('C12','海岳采购部')}
    owners={'O01':'C01','O02':'C02','O03':'C03','O04':'C04','O05':'C05','O06':'C01','O07':'C06','O08':'C07','O09':'C08','O10':'C09','O11':'C10'}
    customers={}
    approved={e['order_ref']:e for e in ev if e['type']=='approve'}
    for e in ev:
        if e['type']=='order':
            key=owners[e['id']]
            if key not in customers:
                customers[key]=Customer(id=key,name=e['customer'],team="一组",owner_id="S01",acquired_on=e['signed_on'],source=e['source_label'],
                  stage="已签约" if e['id'] in approved else '已报价',bucket="预算客户" if key not in ['C04','C10'] else "非预算客户")
        if e['type']=='inquiry':
            key,_=actors[e['person_key']]
            if key in ['C11','C12']:
                customers[key]=Customer(id=key,name="海岳通风" if key=='C12' else "智辰工程",team="一组",owner_id="S01",acquired_on=e['acquired_on'],source=e['platform'],stage="待接收" if key=="C12" else "待跟进",bucket="待评估")
    for e in ev:
        if e['type']=='inquiry':
            current=customers[actors[e['person_key']][0]]
            current.acquired_on=min(current.acquired_on,e['acquired_on'])
    s.add_all(customers.values());s.flush()
    for e in ev:
        if e['type']=='inquiry':
            key,acct=actors[e['person_key']]
            dup=e['id']=='Q05'
            s.add(Inquiry(id=e['id'],customer_id=key,account="云川采购" if dup else acct,platform=e['platform'],date=e['acquired_on'],
                   owner_id="S01",team="一组",created_by="P01",status="重复" if dup else "有效",first_id="Q04" if dup else None,
                   first_key=None if dup else key,assigned="待接收" if key=="C12" else "已接收",origin="sample",reason="同一联系人再次咨询" if dup else ""))
            if e['id']=='Q04':s.flush()
    s.flush()
    links={'O03':'Q01','O09':'Q04','O10':'Q02','O11':'Q03'}
    for e in ev:
        if e['type']=='order':
            k=e['id']
            s.add(Sale(id=k,number=e['contract_no'],customer_id=owners[k],unit=e['customer'],owner_id="S01",team="一组",
             amount=sum(cents(a)for a in e['products'].values()),signed_on=e['signed_on'],category="复购" if k=='O06' else '首购',
             status="已审核" if k in approved else '待审核',channel='1688' if k=='O06' else e['source_label'],inquiry_id=links.get(k),
             reviewed_by="L01" if k in approved else None,reviewed_at=(approved[k]['approved_on']+'T04:00:00+00:00') if k in approved else None,
             origin="sample",payment_terms="分期付款" if k in ("O03","O06","O09") else "合同约定"))
        if e['type']=='receipt':
            key=owners[next(iter(e['allocations']))]
            s.add(Payment(id=e['id'],number='EX-'+e['id'],posted_on=e['posted_on'],amount=cents(e['amount']),actor_id="F01",payer=customers[key].name))
    s.flush()
    for e in ev:
        if e['type']=='order':
            for i,(k,v)in enumerate(e['products'].items(),1):
                s.add(Line(sale_id=e['id'],product=k,seq=i,gross=cents(v),net=cents(v)))
        if e['type']=='receipt':
            for k,v in e['allocations'].items():
                s.add(Allocation(sale_id=k,payment_id=e['id'],actor_id="F01",amount=cents(v)))
    plans={'2027-08':{'C03':70000,'C02':160000,'C01':150000},'2027-09':{'C08':70000,'C07':96000,'C06':30000,'C01':62000,'C05':66000,'C04':48000,'C03':28000}}
    for m,items in plans.items():
        for cid,amt in items.items():
            s.add(Budget(customer_id=cid,month=m,owner_id='S01',bucket=customers[cid].bucket,cash=amt*100,sales=None))