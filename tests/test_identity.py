import json
import pytest
from backend import auth,db
from backend.models import uid,User
from agent.toolkit import check
from test_assistant import EXAMPLE,ORDER_FIELDS
from test_business import order,inquiry

def test_owner_login_logout_and_must_change(web):
    ticket=auth.issue_ticket()
    web.post("session/launch",dict(ticket=ticket))
    web.post("session/launch",dict(ticket=ticket),401)
    web.post("session/logout",{})
    assert web.c.get('/api/state').status_code==401
    web.launch()
    old=uid()
    new=uid()
    dep=web.cmd('department',name='演示业务三部')['id']
    who=web.cmd('user',username='demo3',password=old,department_id=dep,name='演示三',team='三组',role='sales')['id']
    web.post("session/logout",{})
    r=web.post('session/login',dict(username='demo3',password=old))
    assert r['must_change']
    assert web.c.get('/api/state').status_code==428
    web.post('session/password',dict(current=old,password=new))
    assert web.state()['identity']['id']==who
    web.post('session/logout',{})
    web.post('session/login',dict(username='demo3',password=new))
    web.cmd('user',role='sales',username='abc',expect=403)
    web.cmd('provider',name='provider',expect=403)
    with db.Session.begin() as s:
        u=s.get(User,who);u.enabled=False;u.auth_version+=1
    assert web.c.get('/api/state').status_code==401

def test_finance_and_manager_can_only_read_allowed_fields(web):
    web.use('F01')
    finance=web.state()
    assert finance['payments'] and not finance['customers'] and not finance['inquiries']
    assert all(o['status']=='已审核' and 'channel' not in o and 'category' not in o for o in finance['orders'])
    assert '1688' not in str(finance['orders'])
    web.cmd('inquiry',expect=403,**inquiry())
    web.cmd('review',id='O11',version=1,decision='approve',expect=403)
    web.use('B01')
    manager=web.state()
    assert manager['totals']['sales']==48600000 and not manager['audit']
    web.post('contact',dict(kind='customer',id='C01'),403)
    web.cmd('receipt',expect=403)
    web.cmd('order',**order(),expect=403)

def test_sales_ops_scope_and_revoke(web,scripted_model):
    p=scripted_model(EXAMPLE,'order',ORDER_FIELDS)
    web.use('P01')
    d=web.state()
    assert not d['orders'] and not d['payments'] and not d['customers']
    assert d['totals']['effective']==5 and d['totals']['converted']==1
    web.cmd('order',expect=403,**order())
    web.confirm(p,expect=403)
    item=web.cmd('inquiry',**inquiry())
    web.use('S02')
    d=web.state()
    assert not d['orders'] and not d['inquiries'] and not d['customers']
    web.cmd('order',expect=403,**order())
    web.post('contact',dict(kind="customer",id=item['customer_id']),403)
    web.use('S01')
    d=web.state()
    assert d['orders'] and not d['payments'] and not d['tokens'] and not d['providers']
    assert 'payer' not in json.dumps(d['orders'])
    assert web.post('contact',dict(kind='customer',id=item['customer_id']))['phone']=='13800000001'
    assert web.c.get('/api/drafts/'+p['id']).status_code==403

def agent(web,token,tool,expect=200,**params):
    r=web.c.post('/api/v1/agent/'+tool,json=params,headers={'Authorization':'Bearer '+token})
    assert r.status_code==expect,(tool,r.json().get('error',''))
    if expect==200:
        out=r.json()
        check(tool,out,True)
        return out['data']

def test_gateway_seven_tools_and_permission_boundary(web):
    readonly=web.post('agent/token',dict(label='看板',allow_draft=False,days=1))
    writable=web.post('agent/token',dict(label='销售助手',allow_draft=True,days=1))
    rt,wt=readonly['token'],writable['token']
    assert rt not in json.dumps(web.state())
    month='2027-09'
    result=agent(web,rt,'sales_summary',month=month)
    assert result['net_sales']=='486000.00' and result['sales_completion']=='0.810000' and result['receivable_end']=='186000.00'
    assert agent(web,rt,'inquiry_summary',month=month)['duplicates']==1
    assert agent(web,rt,'list_orders',month=month,limit=1)['total']==8
    order_info=agent(web,rt,'get_order',order_id='O03')
    assert order_info['net_amount']=='80000.00' and order_info['receivable']=='0.00'
    assert sorted(p['amount'] for p in order_info['payments'])==['28000.00','52000.00']
    candidates=agent(web,rt,'search_customers',query='云川')
    assert len(candidates['items'])==1
    cid=candidates['items'][0]['customer_id']
    params=dict(customer_id=cid,external_no='CC-2028-001',signed_on='2028-01-16',product_type='圆形',net_amount='2260.10',request_id=uid())
    agent(web,rt,'create_order_draft',403,**params)
    first=agent(web,wt,'create_order_draft',**params)
    assert first['status']=='DRAFT' and first['replayed'] is False
    assert agent(web,wt,'create_order_draft',**params)['replayed']
    agent(web,wt,'create_order_draft',409,**(params|dict(net_amount='5.00')))
    agent(web,rt,'get_order_draft',404,draft_id=first['draft_id'])
    assert agent(web,wt,'get_order_draft',draft_id=first['draft_id'])['status']=='DRAFT'
    assert web.totals('2028-01')['pending']==0
    d=web.c.get('/api/drafts/'+first['draft_id']).json()
    web.confirm(d)
    assert agent(web,wt,'get_order_draft',draft_id=first['draft_id'])['status']=='ADOPTED'
    assert web.totals('2028-01')['pending']==1 and web.totals('2028-01')['sales']==0
    web.cmd('revoke_token',id=writable['id'])
    agent(web,wt,'sales_summary',401,month=month)

def test_admin_is_not_a_sales_account(web):
    who=web.cmd('user',name='配置管理员',username='demo-admin',team='系统组',role='admin',department_id='management',password=uid())['id']
    with db.Session.begin()as s:s.get(User,who).must_change=False
    web.use(who)
    d=web.state()
    assert d['rights']==['admin'] and not d['inquiries'] and not d['orders'] and not d['payments']
    web.post('contact',dict(kind='customer',id='C01'),403)
    web.cmd('user',role='owner',id='U0',version=1,expect=403)
    web.cmd('user',role='admin',username='demo-1',expect=403)
