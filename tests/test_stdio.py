"""Full MCP client ↔ stdio subprocess ↔ loopback HTTP gateway ↔ disposable database."""
import asyncio,os,sys,time,threading,subprocess
from pathlib import Path
import pytest,httpx,uvicorn
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from backend import auth,db,config
from backend.app import app,UI_ORIGIN
from backend.models import Base,uid

def test_real_mcp_stdio():
    assert db.engine.dialect.name=='sqlite'
    Base.metadata.drop_all(db.engine)
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=config.WEB_PORT,log_level="error",proxy_headers=False,access_log=False))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    try:
        start=time.monotonic()
        while not server.started:
            if time.monotonic()-start>10:raise TimeoutError('temporary application failed to start')
            time.sleep(0.02)
        with httpx.Client(base_url=UI_ORIGIN,headers={'X-Junru':'workspace'},trust_env=False)as c:
            entry=c.post('/api/session/launch',json={"ticket":auth.issue_ticket()})
            assert entry.status_code==200
            token=c.post('/api/agent/token',json={"label":"MCP 联调","days":1,"allow_draft":True}).json()
            asyncio.run(probe(token['token']))
            d=c.get('/api/state').json()
            assert d['drafts'][0]['origin']=='mcp' and d['drafts'][0]['status']=='待确认'
            assert len(d['orders'])==11
            assert c.post('/api/command',json=dict(action='revoke_token',key=uid(),data={'id':token['id']})).status_code==200
    finally:
        server.should_exit=True;thread.join(8)
    assert not thread.is_alive()

async def probe(token):
    params=StdioServerParameters(command=sys.executable,args=['-B',str(config.ROOT/'agent'/'server.py'),'--backend','api'],
        env=dict(JUNRU_API_BASE=UI_ORIGIN+'/api/v1',JUNRU_API_TOKEN=token,PYTHONUTF8='1',PYTHONIOENCODING='utf-8'))
    async with stdio_client(params) as streams:
        async with ClientSession(*streams)as client:
            await client.initialize()
            tools=await client.list_tools()
            from agent.extended_schemas import REPORTS
            assert {t.name for t in tools.tools}==set(REPORTS)|{"sales_summary","inquiry_summary","list_orders","search_customers",
                "get_order","get_order_draft","create_order_draft","cash_summary","deal_queue",
                "list_payments","get_payment","receivables","list_inquiries","list_deals","customer_followups","find_subjects"}
            async def call(name,**params):
                response=await client.call_tool(name,params)
                assert not response.isError,name
                return response.structuredContent["data"]
            assert (await call('ad_monitor',month='2027-09'))['title']=='店铺投放'
            assert (await call('cash_balance',month='2027-09'))['total']==1
            assert (await call('list_cash_pool',month='2027-09'))['title']=='跨月待分配'
            assert (await call('online_gaps',month='2027-09'))['total']>0
            assert (await call('sales_details',month='2027-09',customer_id='C08'))['total']==1
            assert (await call('sales_summary',month="2027-09"))['net_sales']=='486000.00'
            assert (await call('inquiry_summary',month="2027-09"))['effective']==5
            orders=await call('list_orders',month="2027-09")
            assert orders['total']==8
            info=await call('get_order',order_id='O09')
            assert info['receivable']=='80000.00'
            assert (await call('get_order',external_no=info['external_no']))['order_id']=='O09'
            assert (await call('deal_queue',month='2027-09'))['total']==6
            assert (await call('cash_summary',month='2027-09'))['allocated']=='328000.00'
            customers=await call('search_customers',query='云川')
            cid=customers['items'][0]['customer_id']
            assert (await call('find_subjects',kind="customer",query='云川'))['items'][0]['id']==cid
            narrow=dict(month="2027-09",customer_id=cid)
            receipts=await call('list_payments',**narrow)
            assert receipts['scoped'] and receipts['net_received']=='48000.00'
            assert (await call('get_payment',payment_id=receipts['items'][0]['payment_id']))['splits'][0]['order_id']=='O09'
            assert (await call('receivables',**narrow))['receivable']=='80000.00'
            assert (await call('list_inquiries',**narrow))['effective']==1
            assert (await call('list_deals',**narrow))['total']==1
            assert 'items' in (await call('customer_followups',**narrow))
            draft=await call('create_order_draft',customer_id=customers['items'][0]['customer_id'],
                  request_id=uid(),external_no='DEMO-01',signed_on='2027-09-29',product_type='圆形',net_amount='1300.00')
            assert (await call('get_order_draft',draft_id=draft['draft_id']))['status']=='DRAFT'