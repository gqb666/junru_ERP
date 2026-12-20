import json
from pathlib import Path
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
import pytest
from backend.models import uid
from backend.core import cents,Rule
from backend.trading import allocate_exact

def inquiry(**extra):
    return dict(date='2026-12-20',account='000123',platform='1688',team='一组',owner_id='S01',phone='13800000001')|extra

def order(**extra):
    return dict(number="SIGN-001",name='演示企业甲',owner_id='S01',signed_on='2027-01-16',channel='1688',category='首购',
        lines=[dict(product="方形",amount="60000"),dict(product="圆形",amount="40000")],amount="100000")|extra

def split(sale,n):return dict(sale_id=sale,amount=str(n))

def test_ledger_reference(web):
    expected=json.loads((Path(__file__).parents[1]/'fixtures/expected.json').read_text(encoding='utf8'))["scenarios"]["prototype"]["initial"]["months"]
    for month,v in expected.items():
        d=web.state(month)
        t=d['totals']
        for key in ['sales_completion','cash_completion']:
            n=t['sales'if key=='sales_completion'else'cash'];total=t['target'if key=='sales_completion'else'cash_budget']
            assert round(n/total,6)==float(v[key])
        for key in ('approved_orders','inquiries','effective','duplicates'):
            assert t['approved'if key=='approved_orders'else key]==v[key]
        for name,old in [('sales','net_sales'),('cash','allocated_cash'),('net_received','net_cash'),('signed_collected','signed_month_collected'),
                         ('unassigned','unallocated_cash'),('due','receivable_end')]:
            assert t[name]==cents(v[old])
        assert sum(r['sales'] for r in d['people'])==sum(c['sales'] for c in d['channels'])==sum(c['sales']for c in d['details'])==t['sales']
        assert sum(t['products'].values())==t['sales']
        assert sum(c['cash']for c in d['details'])==t['cash']
        for p,x in v['sales_by_product'].items():assert t['products'][p]==cents(x)
    assert t['pending_amount']==8800000
    selected=next(o for o in d['orders'] if o['status']=='待审核' and o['amount']==5200000)
    web.cmd('review',id=selected['id'],version=selected['version'],decision='approve')
    t=web.totals()
    assert [t[k] for k in ('sales','cash','due')]==[53800000,32800000,23800000]

def test_identity_retry_cross_month_transfer(web):
    key=uid()
    first=web.cmd('inquiry',key=key,**inquiry())
    assert web.cmd('inquiry',key=key,**inquiry())['id']==first['id']
    web.cmd('inquiry',key=key,expect=409,**inquiry(phone=''))
    duplicate=web.cmd('inquiry',**inquiry(platform='百度',date='2026-12-29'))
    assert duplicate['status']=='待核'
    web.cmd('inquiry_review',id=duplicate['id'],version=1,status='重复',first_id=first['id'],reason='已核实同一采购')
    t=web.totals("2026-12")
    assert (t["inquiries"],t["effective"],t["duplicates"])==(2,1,1)
    assert web.totals('2026-12','&channel=百度')['effective']==0
    cid=first['customer_id']
    sale=web.cmd('order',**order(customer_id=cid,inquiry_id=first['id']))
    o=sale['id']
    p=web.cmd('receipt',payer='演示企业甲',number='P1',posted_on='2027-01-17',amount='30000')['id']
    t=web.totals('2027-01')
    assert (t['sales'],t['cash'],t['net_received'],t['unassigned'])==(0,0,3000000,3000000)
    web.cmd('allocate',id=p,version=1,splits=[split(o,30000)],expect=422)
    vote=uid()
    web.cmd('review',id=o,decision='approve',version=1,key=vote)
    assert web.cmd('review',id=o,decision='approve',version=1,key=vote)['replayed']
    web.cmd('review',id=o,decision='approve',version=1,expect=409)
    web.cmd('allocate',id=p,version=1,splits=[split(o,30000)])
    t=web.totals('2027-01')
    assert (t['sales'],t['cash'],t['due'],t['unassigned'])==(10000000,3000000,7000000,0)
    assert web.totals('2027-02')['cash']==0
    web.cmd('receipt',payer='演示企业甲',number='P2',posted_on='2027-03-05',amount='70000',splits=[split(o,70000)])
    assert web.totals('2027-03')['due']==0
    c=next(c for c in web.state()['customers'] if c['id']==cid)
    web.cmd('assign',customer_id=cid,version=c['version'],owner_id='S02',reason='客户要求',expect=422)
    web.cmd('assign',customer_id=cid,version=c['version'],owner_id='S02',reason='客户要求',agreed=True)
    assert web.totals('2027-01','&owner=S01')['sales']==10000000
    assert web.totals('2027-01','&owner=S02')['sales']==0

def test_refund_split_and_adjustment(web):
    cid=web.cmd('customer',owner_id='S01',name='演示企业乙',date='2027-04-01')['id']
    ids=[]
    for k,n in [('方形','1000.25'),('圆形','499.75')]:
        o=web.cmd('order',**order(number='A'+n,customer_id=cid,signed_on='2027-04-01',amount=n,lines=[dict(product=k,amount=n)],channel='线下开发'))['id']
        web.cmd('review',id=o,version=1,decision='approve')
        ids.append(o)
    p=web.cmd('receipt',number='CASH',posted_on='2027-04-06',amount='1600',payer='乙',
              splits=[split(ids[0],'1000.25'),split(ids[1],'499.75')])['id']
    t=web.totals('2027-04')
    assert [t[k]for k in ('sales','net_received','unassigned','cash','inquiries')]==[150000,160000,10000,150000,0]
    web.cmd('allocate',id=p,version=1,splits=[split(ids[0],1)],expect=422)
    web.cmd('change',id=ids[0],version=2,effective_on='2027-05-03',direction='减少',reason='退货',amount='199.99')
    refund=dict(number='REF',posted_on='2027-05-04',amount='199.99',payer='乙',original_id=p,note='退款')
    web.cmd('receipt',**refund,expect=422)
    ref=uid()
    for k in range(2):web.cmd('receipt',key=ref,**refund,splits=[split(ids[0],'199.99')])
    t=web.totals('2027-05')
    assert (t['sales'],t['net_received'],t['cash'],t['unassigned'],t['due'])==(-19999,-19999,-19999,0,0)
    assert web.totals('2027-04')['sales']==150000
    assert sum(t['products'].values())==t['sales']
    assert next(i for i in web.state()['payments']if i['id']==p)['available']==10000

def test_same_platform_and_mixed_phone(web):
    a=web.cmd('inquiry',**inquiry())
    b=web.cmd('inquiry',**inquiry())
    assert b['status']=='重复' and b['customer_id']==a['customer_id']
    assert web.cmd('inquiry',**inquiry(phone='13800000007'))['status']=='待核'
    assert web.cmd('inquiry',**inquiry(account='另一账号'))['status']=='待核'
    assert web.cmd('inquiry',**inquiry(account='电话',phone='021-88888888'))['status']=='待核'
    web.cmd('inquiry',**inquiry(platform='线下开发'),expect=422)
    web.cmd('inquiry',**inquiry(extra='foo'),expect=422)
    web.cmd('inquiry',**inquiry(team='二组'),expect=422)
    web.cmd('inquiry_review',id=a['id'],version=1,status='无效',reason='不能删除首询',expect=422)
    assert web.totals('2026-12')['effective']==1

def test_discount_reject_reopen_stale_concurrency(web):
    web.cmd("order",**order(discount='10'),expect=422)
    details=order(discount='10000',amount='90000')
    o=web.cmd('order',**details)['id']
    web.cmd('review',id=o,version=1,decision='reject',reason='补充付款方式')
    info=next(x for x in web.state()['orders'] if x['id']==o)
    web.cmd('order',**(details|dict(edit_id=o,version=2,customer_id=info['customer_id'],payment_terms='全款')))
    info=next(x for x in web.state()['orders'] if x['id']==o)
    assert [l['net']for l in info['lines']]==[5400000,3600000]
    def act(n):
        return web.c.post('/api/command',json=dict(action='review',key=uid(),data=dict(id=o,version=3,decision='approve'))).status_code
    with ThreadPoolExecutor(max_workers=3)as executor:assert sorted(executor.map(act,range(3)))==[200,409,409]
    assert web.totals('2027-01')['sales']==9000000
    for total in range(6):
        pieces=allocate_exact([1]*5,total)
        assert sum(pieces)==total and all(0<=n<=1 for n in pieces)
        assert pieces==allocate_exact([1]*5,total)
    assert allocate_exact([100,100,100],200)==[67,67,66]

def test_budget_no_sales_and_whole_history(web):
    z=web.cmd('customer',name='临时档案',date='2027-02-01',owner_id='S01')
    web.cmd('follow',customer_id=z['id'],version=1,date='2027-02-10',stage='已报价',content='说明报价')
    web.cmd('follow',customer_id=z['id'],version=2,date='2027-02-05',stage='已联系',content='补记电话')
    web.cmd('budget',customer_id=z['id'],version=3,month='2027-02',bucket='非预算客户',cash='1200',sales=None)
    d=web.state('2027-02')
    assert next(c for c in d['customers']if c['id']==z['id'])['stage']=='已报价'
    assert d['totals']['cash_budget']==120000
    assert d['details'][0]['sales_budget'] is None
    assert d['totals']['target'] is None
    web.cmd('goal',month='2027-02',owner_id='S01',target=0)
    assert web.totals('2027-02')['target']==0

@pytest.mark.parametrize('v',['1.234','-3','.34','NaN','0,0002','1e4','99999999999999999'])
def test_money_invalid(v):
    with pytest.raises(Rule):cents(v)



def test_assigned_status_follows_the_existing_customer(web):
    first=web.cmd('inquiry',**inquiry())
    web.cmd("follow",customer_id=first["customer_id"],version=1,stage="待跟进",content="已接收",date="2026-12-21")
    auto=web.cmd("inquiry",**inquiry(date="2026-12-22"))
    reviewed=web.cmd("inquiry",**inquiry(platform="百度",date="2026-12-23"))
    web.cmd("inquiry_review",id=reviewed["id"],version=1,status="重复",first_id=first["id"],reason="同一采购")
    all_rows=web.state("2026-12")
    chosen=[r for r in all_rows["inquiries"] if r["id"] in {first["id"],auto["id"],reviewed["id"]}]
    assert len(chosen)==3 and all(i["assigned"]=="已接收" for i in chosen)
    assert all_rows["totals"]["effective"]==1 and all_rows["totals"]["duplicates"]==2


def test_prior_month_cash_explained_without_receipt_access(web):
    web.use('S01')
    state=web.state()
    assert state["totals"]["prior_cash"]==2800000
    assert state["totals"]["signed_collected"]==30000000 and state["totals"]["cash"]==32800000
    assert not state["payments"] and all(not r["payments"] for r in state["orders"])


def test_order_approval_does_not_leave_customer_waiting_for_acceptance(web):
    first=web.cmd('inquiry',**inquiry())
    sale=web.cmd('order',**order(customer_id=first["customer_id"],inquiry_id=first["id"]))
    web.cmd('review',id=sale['id'],version=1,decision='approve')
    view=web.state('2027-01')
    assert next(i for i in view['inquiries'] if i['id']==first['id'])['assigned']=="已接收"
    assert next(i for i in view['customers'] if i['id']==first['customer_id'])['stage']=="已签约"
