"""Simulate model decisions. The actual customer example never enters this suite."""
from copy import deepcopy
from backend.models import uid
from backend import db

def report(**patch):
    return dict(name="示例消防设备有限公司",product="水箱",amount="1250",client_type="水箱厂",channel="1688",
                category="首购",placed_on="2026-12-18",lead_on="2025-12-18",address="南京",rate="20%",
                note="客户不愿意操作",number="未录",owner="林晓",store="")|patch

def test_operator_confirm_and_supplement(web,scripted_model):
    fixture="群里的销售报单。客户不愿意操作。@林晓"
    initial=web.state('2026-12')
    web.use('P01')
    draft=scripted_model(fixture,'slip',report(),kind='inquiry')
    assert draft["kind"]=='slip' and draft["model_name"]=='fixture-model'
    assert not web.state()['slips']
    row=draft['records'][0]
    assert row['owner_id']==row['number']==''
    assert row['rate']=='20' and row['product']=='水箱'
    assert row['placed_on']=='2026-12-18' and row['lead_on']=='2025-12-18'
    assert row['note']=='客户不愿意操作'
    web.confirm(draft,confirmed=False,expect=422)
    key=uid()
    registered=web.confirm(draft,key=key)
    assert web.confirm(draft,key=key)['id']==registered['id']
    web.confirm(draft,expect=409)
    assert len(web.state()['slips'])==1
    record=web.state('2026-12')['slips'][0]
    assert record['status']=='待补单号' and record['gross']==25000 and record['amount']==125000
    assert record['actor_id']=='P01'
    assert web.c.get('/api/drafts/'+record['id']).status_code==403
    copy=scripted_model(fixture,'slip',report())
    web.confirm(copy,expect=409)
    web.cmd('slip',id=record['id'],version=record['version'],row=row|dict(owner_id='S01',number='G-123'),confirmed=True)
    web.cmd('slip',id=record['id'],version=record['version'],row=row,confirmed=True,expect=409)
    assert len(web.state()['slips'])==1
    web.use('S02')
    assert web.state()['slips']==[]
    web.use('S01')
    assert web.state()['slips'][0]['row']['number']=='G-123'
    web.cmd('slip',id=record['id'],version=2,row=row,confirmed=True,expect=403)
    web.use('F01')
    assert web.state()['slips']==[]
    web.launch()
    after=web.state('2026-12')
    for k in ['totals','orders','inquiries','customers','payments']:
        assert after[k]==initial[k]
    assert len(after['slips'])==1

def test_same_number_reconcile_without_duplicate_sale(web,scripted_model):
    initial=web.state()
    record=report(number="JR-2709-006",amount="128000",placed_on="2027-09-28",owner="林晓",
                  owner_evidence="报单销售：林晓")
    draft=scripted_model("报单销售：林晓",'slip',record,kind="order")
    assert draft['kind']=='slip'
    assert draft['records'][0]['owner_id']=='S01'
    web.confirm(draft)
    current=web.state()
    assert current["totals"]==initial["totals"]
    assert current['slips'][0]['status']=='同号同额'
    assert current['slips'][0]['order_id']=='O09'
    web.cmd("slip",row=draft['records'][0],confirmed=True,expect=409)
    reg=current['slips'][0]
    web.cmd("slip",row=reg['row']|dict(amount='1000.50'),id=reg['id'],version=1,confirmed=True)
    after=web.state()
    assert after['slips'][0]['status']=='金额差异'
    assert after['totals']==initial['totals']

def test_slip_batch_atomic_and_role_check(web,scripted_model):
    scripted_model("群报单",'order',dict(name='错误类型'),kind='slip',expect=422)
    assert not web.state()['drafts'] and not web.state()['slips']
    draft=scripted_model("测试材料",'slip',report(),report(name='示例乙',amount="430"))
    edited=deepcopy(draft['records'])
    edited[1]['lead_on']='2026-12-20'
    web.confirm(draft,records=edited,expect=422)
    assert not web.state()['slips']
    web.confirm(draft)
    assert len(web.state()['slips'])==2
    web.use('S01')
    scripted_model("销售报单",'slip',report(),expect=403)
    web.use('P01')
    assert not web.state()['slips']
    web.cmd('slip',row=edited[0],confirmed=False,expect=422)
    web.cmd('slip',row=edited[0]|dict(signed_on='2026-12-18'),confirmed=True,expect=422)
    assert not web.state()['slips']
