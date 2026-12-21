from decimal import Decimal

from backend.models import Sale,uid
from backend import db
from backend.deals import unpack
from test_business import order

def get_order(web,key):
    return next(o for o in web.state()['orders'] if o['id']==key)

def test_monthly_sales_only_once(web):
    d=web.state()
    rows=[o for o in d['orders'] if o['status']=='已审核' and o['signed_on'].startswith('2027-09')]
    assert len(rows)==6 and len(set(o['id'] for o in rows))==6
    assert sum(o['category']=='首购' for o in rows)==5
    assert sum(o['deal']['period_amount']for o in rows)==d['totals']['sales']==48600000
    assert get_order(web,'O09')['deal']['lead_on']=='2027-09-15'
    assert not get_order(web,'O09')['deal']['extra'].get('won_on')
    assert get_order(web,'O06')['deal']['lead_on'] is None
    assert get_order(web,'O06')['deal']['estimated_gross'] is None
    web.cmd('deal',id='O11',version=1,extra={},expect=422)
    web.cmd('deal',id='O09',version=1,extra={'lead_on':'2027-09-09'},expect=422)
    web.cmd('deal',id='O09',version=1,extra={'store':'百度搜索'},expect=422)
    web.cmd('deal',id='O09',version=1,extra={'store':'1688君如联营'},expect=422)
    info=dict(won_on='2027-10-01',store='1688君如',client_type='终端-公司采购',address='示范园区',rate='18%',period_label='线上新增')
    web.cmd('deal',id='O09',version=1,extra=info)
    o=get_order(web,'O09')
    assert o["deal"]["estimated_gross"]==2304000
    assert o["deal"]["days"]==16
    assert o["deal"]["extra"]["won_on"]=='2027-10-01' and o['signed_on']=='2027-09-26'
    assert web.totals()==d['totals']
    assert web.totals('2027-10')['sales']==0
    web.cmd('deal',id='O09',version=1,extra=info,expect=409)
    web.cmd('deal',id='O09',version=2,extra=info,check='一致',basis='',expect=422)
    web.cmd('deal',id='O09',version=2,extra=info,check='一致',basis='与模拟凭证核对')
    assert get_order(web,'O09')['deal']['review']['status']=='一致'
    web.use('S01')
    web.cmd('deal',id='O09',version=3,extra=info,check='有差异',basis='试用',expect=403)
    web.cmd('deal',id='O09',version=3,extra=info|dict(rate='0'))
    revised=get_order(web,'O09')['deal']
    assert revised['review']['status']=='待核' and revised['estimated_gross']==0
    web.cmd('deal',id='O09',version=4,extra=info,category='复购',expect=403)
    web.launch()
    web.cmd('deal',id='O09',version=4,extra=info,category='复购')
    assert get_order(web,'O09')['category']=='复购'
    assert web.totals()['sales']==48600000
    web.use("S02")
    web.cmd('deal',id='O09',version=4,extra=info,expect=403)

def test_operator_restricted_projection(web):
    web.use('P01')
    data=web.state()
    assert 'deals' in data['rights']
    assert not data['orders']
    assert len(data["conversions"])==2
    assert all(set(i)=={'id','inquiry_id','signed_on','owner_id','category'} for i in data["conversions"])
    assert {i['inquiry_id'] for i in data['conversions']}=={'Q01','Q04'}
    web.cmd('deal',id='O09',version=1,extra={},expect=403)
    web.use("F01")
    d=web.state()
    assert 'deals' not in d['rights'] and not d['deal_sources'] and not d['conversions']
    assert all('deal' not in o for o in d['orders'])

def test_legacy_table_preview_keeps_dates_and_contract_note(web,scripted_model):
    header='序号\t信息获取日期\t成交日期\t平台\t分组\t人员\t客户类别\t合同编号\t是否一致\t客户名称\t采购产品\t项目地址\t销售额\t预估利润率\t毛利润\t时间点'
    row='1\t2027/8/1\t2027/9/3\t首购-1688君如联营\t一组\t林晓\t终端-公司采购\tJT-901\t一致\t模拟工厂\t方形\t园区\t￥12,000.01\t15%\t999\t线上新增'
    output=dict(number='JT-901',signed_on='',won_on='2027-09-03',lead_on='2027-08-01',
                name='模拟工厂',owner='林晓',category='首购',channel='1688',store='1688君如联营',
                address='园区',client_type='终端-公司采购',amount='12000.01',rate='15',period_label='线上新增',
                lines=[dict(product='方形',amount='12000.01')],review={'status':'一致'},estimated_gross='999')
    draft=scripted_model('2027年1月销售成交客户信息统计表\n'+header+'\n'+row,'order',output)
    r=draft['records'][0]
    assert r['category']=='首购' and r['channel']=='1688'
    assert r['deal']['store']=='1688君如'
    assert '联营已停用' in str(draft['warnings'])
    assert r['signed_on']=='' and r['deal']['won_on']=='2027-09-03' and r['deal']['lead_on']=='2027-08-01'
    assert r['amount']=='12000.01'
    web.confirm(draft,expect=422)
    r.update(signed_on='2027-09-28',note='独立模拟备注')
    ref=web.confirm(draft)['id']
    result=get_order(web,ref)
    assert result['note']=='独立模拟备注' and result['deal']['estimated_gross']==180000
    assert not result['deal']['review']
    assert web.totals()['sales']==48600000
    with db.Session()as s:
        raw=s.get(Sale,ref).note
        assert '园区' not in raw and '独立模拟备注' not in raw
        assert unpack(raw)[0]=='独立模拟备注'
    web.cmd('review',id=ref,decision="approve",version=1)
    assert web.totals()['sales']==49800001
    assert unpack("历史纯文本")==("历史纯文本",{})

def test_order_no_implicit_approval_and_plain_text(web,scripted_model):
    q='客户：演示公司，合同编号 CD-2027，信息获取日期 2027-08-15，成交日期 2027-09-02，方形2万元，店铺 1688君如，林晓，预估利润率 15%'
    draft=scripted_model(q,'order',dict(name='演示公司',number='CD-2027',lead_on='2027-08-15',
       won_on='2027-09-02',amount='20000',owner='林晓',channel='1688',store='1688君如',rate='15',
       lines=[dict(product='方形',amount='20000')]))
    row=draft['records'][0]
    assert row['signed_on']=='' and row['deal']['won_on']=='2027-09-02'
    web.cmd('order',**order(deal={'review':{'status':'一致'}}),expect=422)
    web.cmd('order',**order(deal={'rate':'101'}),expect=422)
    web.cmd('order',**order(deal={'lead_on':'2027-01-16','won_on':'2027-01-10'}),expect=422)
