"""Regression tests for first-party store attribution. No company data or external model."""
from backend import db
from backend.models import Inquiry, Customer, uid
from test_slips import report

ACCOUNT='001273'
NAME='测试水箱建设有限公司'

def inquire(web,store,account=ACCOUNT,day='2025-12-18',phone=''):
    return web.cmd("inquiry",date=day,platform=store,account=account,team='一组',owner_id='S01',phone=phone)

def rename(web,record,name=NAME):
    web.cmd('follow',customer_id=record['customer_id'],version=1,name=name,date='2025-12-19',content='核对公司全名',stage='已联系')

def matches(web,**more):
    return web.post('slips/stores',dict(name=NAME,channel='1688',lead_on='2025-12-18',placed_on='2026-12-18')|more)

def test_unique_name_cross_year_and_preserve_explicit(web,scripted_model):
    ref=inquire(web,'1688君如')
    rename(web,ref)
    before=web.state('2026-12')
    preview=scripted_model('测试报单','slip',report(name=NAME))
    r=preview['records'][0]
    assert r['store']=='1688君如' and r['store_inquiry_id']==ref['id'] and r['store_origin']=='auto'
    assert '1688君如' not in scripted_model.calls[-1][-1]['content']
    assert not web.state()['slips']
    web.confirm(preview)
    final=web.state('2026-12')
    assert final['slips'][0]['row']['store_inquiry_id']==ref['id']
    for k in ['inquiries','orders','payments','totals','customers']:
        assert before[k]==final[k]
    explicit=scripted_model('原文给店名','slip',report(name=NAME,store='1688君梦',product='管道'))
    chosen=explicit['records'][0]
    assert chosen['store']=='1688君梦' and not chosen.get('store_inquiry_id')
    web.confirm(explicit)
    assert next(x for x in web.state()['slips'] if x['row']['product']=='管道')['row']['store']=='1688君梦'

def test_multiple_stores_choose_and_validate(web,scripted_model):
    web.use('P01')
    first=inquire(web,'1688君如')
    web.launch()
    rename(web,first)
    web.use('P01')
    other=inquire(web,'1688君梦',day='2025-12-20')
    again=inquire(web,'1688君如',day='2025-12-21')
    assert again['status']==other['status']=='重复'
    results=matches(web)
    assert not results['auto_id']
    assert [m['store']for m in results['matches']]==['1688君如','1688君梦']
    assert results['matches'][0]['id']==first['id']
    assert web.totals('2025-12')['effective']==1
    assert web.totals('2025-12','&channel=1688')['duplicates']==2
    draft=scripted_model('销售群报单','slip',report(name=NAME))
    row=draft['records'][0]
    assert not row['store']
    web.confirm(draft,expect=409)
    row.update(store_origin='auto',store_inquiry_id=other['id'],store='1688君梦')
    web.confirm(draft,expect=409)
    row.update(store_origin='chosen',store='1688君如')
    web.confirm(draft,expect=409)
    row.update(store='1688君梦')
    web.cmd('draft_save',id=draft['id'],version=1,records=[row])
    current=web.c.get('/api/drafts/'+draft['id']).json()
    assert current['records'][0]['store_inquiry_id']==other['id']
    web.confirm(current)
    stored=web.state()['slips'][0]['row']
    assert stored['store_origin']=='chosen' and stored['store']=='1688君梦'
    assert web.totals('2025-12')['inquiries']==3

def test_same_store_dedup_and_changed_sources(web,scripted_model):
    primary=inquire(web,'1688君如')
    rename(web,primary)
    second=inquire(web,'1688君如',day='2026-01-01')
    assert second['status']=='重复'
    assert matches(web)['auto_id']==primary['id']
    draft=scripted_model('测试','slip',report(name=NAME))
    web.cmd('inquiry_store',id=primary['id'],version=2,store='1688君梦')
    web.confirm(draft,expect=409)
    fresh=web.c.get('/api/drafts/'+draft['id']).json()['records'][0]
    assert fresh['store']=='' and not fresh.get('store_inquiry_id')
    fresh.update(store_origin='skip')
    web.confirm(draft,records=[fresh])
    assert web.state()['slips'][0]['row']['store']==''

def test_old_draft_and_legacy_shop(web,scripted_model):
    draft=scripted_model('测试','slip',report(name='云川环保科技',placed_on='2027-09-25',lead_on='2027-09-15'))
    assert not draft['records'][0]['store']
    assert matches(web,name='云川环保科技',placed_on='2027-09-25')['generic']
    web.cmd('inquiry_store',id='Q04',version=1,store='百度搜索',expect=422)
    web.cmd('inquiry_store',id='Q04',version=1,store='1688智洁')
    web.cmd('inquiry_store',id='Q04',version=1,store='',expect=409)
    r=web.c.get('/api/drafts/'+draft['id']).json()['records'][0]
    assert r['store']=='1688智洁' and r['store_inquiry_id']=='Q04'
    web.cmd('inquiry_store',id='Q04',version=2,store='')
    assert not web.c.get('/api/drafts/'+draft['id']).json()['records'][0]['store']

def test_no_match_or_inaccessible_never_auto_select(web):
    mine=inquire(web,'1688君梦')
    rename(web,mine)
    assert not matches(web,channel='百度')['matches']
    assert not matches(web,channel='线下开发')['matches']
    assert not matches(web,placed_on='2025-12-17')['matches']
    assert not matches(web,name='测试水箱')['matches']
    assert matches(web,lead_account=ACCOUNT)['auto_id']==mine['id']
    assert not matches(web,lead_account='1273')['matches']
    web.use('P01')
    assert not matches(web)['matches']
    web.cmd('inquiry_store',id=mine['id'],version=2,store='',expect=403)
    row=report(name=NAME,store='1688君梦',store_inquiry_id=mine['id'],store_origin='chosen')
    row.pop('owner')
    web.cmd('slip',row=row,confirmed=True,expect=409)
    web.launch()
    web.cmd('inquiry_review',id=mine['id'],version=2,status='无效',reason='测试失效')
    assert not matches(web)['matches']
    pending=inquire(web,'1688君梦',account='电话',phone='13800000007')
    assert pending['status']=='待核'
    rename(web,pending)
    assert not matches(web)['matches']
    web.use('S01')
    web.post('slips/stores',dict(name=NAME),403)

def test_six_field_intake_and_smart_store_projection(web,scripted_model):
    draft=scripted_model('明确店铺来询','inquiry',dict(account='00088',platform='1688',store='1688君梦',date='2026-11-10',owner='林晓',team='一组'))
    row=draft['records'][0]
    assert len(row)==6 and row['platform']=='1688君梦'
    ref=web.confirm(draft)['id']
    i=next(r for r in web.state()['inquiries']if r['id']==ref)
    assert i['platform']=='1688' and i['store']=='1688君梦'
    assert web.totals('2026-11','&channel=1688')['inquiries']==1
    web.cmd('order',number='STORE-2602',customer_id=i['customer_id'],inquiry_id=i['id'],signed_on='2026-11-15',
            owner_id='S01',category='首购',channel='1688',lines=[{'product':'外购','amount':'100'}],amount='100')

def test_date_and_channel_are_never_identity(web,scripted_model):
    a=inquire(web,'1688君如',account='0019998')
    result=matches(web)
    assert not result['matches'] and not result['auto_id']
    assert result['suggestions'][0]['id']==a['id']
    draft=scripted_model('群报单','slip',report(name=NAME,store='1688'))
    row=draft['records'][0]
    assert not row['store']
    row.update(store='1688君如',store_origin='auto',store_inquiry_id=a['id'])
    web.confirm(draft,expect=409)
    row['store_origin']='chosen'
    web.confirm(draft)
    assert web.state()['slips'][0]['row']['store_inquiry_id']==a['id']
