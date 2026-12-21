"""Sales-first deal flow against disposable records. Never creates a group report."""
from backend.models import uid
from test_business import order
from test_permissions import apply
from test_store_link import inquire, rename


MONTH = '2027-01'


def contract(view, sale_id):
    rows = [o for o in view['contract_orders'] if o['id'] == sale_id]
    assert len(rows) == 1
    return rows[0]


def approved(web, **fields):
    sale = web.cmd('order', **order(**fields))
    web.cmd('review', id=sale['id'], version=1, decision='approve')
    return sale['id']


def verify_data(o, **changes):
    link = o['deal']['match']
    return dict(id=o['id'], version=o['version'], match_token=link['token'],
                inquiry_id=link['selected_id'], channel=o['channel'], category=o['category'],
                extra={}) | changes


def test_one_contract_after_approval_and_one_cross_year_inquiry(web):
    web.use('P01')
    first = inquire(web, '1688君如')
    web.use('S01')
    sale_id = web.cmd('order', **order(customer_id=first['customer_id'], channel='待定'))['id']
    web.use('L01')
    assert not any(o['id'] == sale_id for o in web.state(MONTH)['contract_orders'])
    assert web.totals(MONTH)['sales'] == 0
    vote = dict(id=sale_id, version=1, decision='approve', key=uid())
    web.cmd('review', **vote)
    assert web.cmd('review', **vote)['replayed']

    web.use('P01')
    snapshot = web.state(MONTH)
    assert not snapshot['orders'] and not snapshot['payments'] and not snapshot['slips']
    o = contract(snapshot, sale_id)
    assert (o['number'], o['amount'], o['owner_id']) == ('SIGN-001', 10000000, 'S01')
    assert o['signed_on'] == '2027-01-16' and len(o['lines']) == 2
    assert o['channel'] == '1688'
    info = o['deal']
    link = info['match']
    assert link['state'] == 'auto' and not link['verified']
    assert link['selected_id'] == first['id'] and [i['id'] for i in link['candidates']] == [first['id']]
    assert info['lead_on'] == '2025-12-18' and info['extra']['store'] == '1688君如'
    confirmation = verify_data(o, extra={'address': '模拟园区', 'rate': '18'}, key=uid())
    web.cmd('verify_deal', **confirmation)
    assert web.cmd('verify_deal', **confirmation)['replayed']

    web.launch()
    state = web.state(MONTH)
    result = contract(state, sale_id)
    assert result['deal']['match']['verified']
    assert result['deal']['extra']['address'] == '模拟园区'
    assert result['deal']['extra']['store'] == '1688君如'
    assert result['deal']['estimated_gross'] == 1800000
    assert not state['slips']
    assert len([o for o in state['orders'] if o['id'] == sale_id]) == 1
    assert [state['totals'][k] for k in ('sales', 'approved', 'cash')] == [10000000, 1, 0]
    assert web.totals('2025-12')['sales'] == 0


def test_choose_one_of_distinct_inquiries_even_if_shops_repeat(web):
    web.use('P01')
    first = inquire(web, '1688君如')
    second = inquire(web, '1688君如', day='2025-12-19')
    assert second['status'] == '重复'
    web.launch()
    sale_id = approved(web, customer_id=first['customer_id'])
    web.use('P01')
    o = contract(web.state(MONTH), sale_id)
    match = o['deal']['match']
    assert match['state'] == 'multiple' and not match['selected_id']
    assert {x['id'] for x in match['candidates']} == {first['id'], second['id']}
    incomplete = verify_data(o)
    incomplete.pop('inquiry_id')
    web.cmd('verify_deal', expect=422, **incomplete)
    web.cmd('verify_deal', **verify_data(o, inquiry_id=second['id']))
    d = web.state(MONTH)
    info = contract(d, sale_id)['deal']
    assert info['match']['verified'] and info['match']['selected_id'] == second['id']
    assert info['lead_on'] == '2025-12-19'
    assert info['extra']['store'] == '1688君如'
    assert [r['inquiry_id'] for r in d['conversions'] if r['id'] == sale_id] == [first['id']]
    counts = web.totals('2025-12')
    assert (counts['inquiries'], counts['effective'], counts['duplicates']) == (2, 1, 1)
    web.launch()
    assert web.totals(MONTH)['sales'] == 10000000


def test_different_store_and_stale_candidate_snapshot(web):
    first = inquire(web, '1688君如')
    second = inquire(web, '1688君梦', day='2025-12-22')
    sale_id = approved(web, customer_id=first['customer_id'])
    o = contract(web.state(MONTH), sale_id)
    assert o['deal']['match']['state'] == 'multiple'
    stale = verify_data(o, inquiry_id=second['id'])
    current=next(i for i in web.state(MONTH)['inquiries'] if i['id']==second['id'])
    assert current['assigned']=='已接收' and current['version']==2
    web.cmd('inquiry_store', id=second['id'], version=1, store='1688智洁',expect=409)
    web.cmd('inquiry_store', id=second['id'], version=current['version'], store='1688智洁')
    web.cmd('verify_deal', **stale, expect=409)
    fresh = contract(web.state(MONTH), sale_id)
    assert not fresh['deal']['match']['verified']
    assert fresh['deal']['match']['token'] != stale['match_token']
    payload = verify_data(fresh, inquiry_id=second['id'])
    web.cmd('verify_deal', **payload)
    web.cmd('verify_deal', **payload, expect=409)
    result = contract(web.state(MONTH), sale_id)
    assert result['deal']['match']['selected_id'] == second['id']
    assert result['deal']['extra']['store'] == '1688智洁'
    assert result['deal']['lead_on'] == '2025-12-22' and result['channel'] == '1688'


def test_manual_supplement_cannot_attach_unrelated_inquiry(web):
    other = inquire(web, '1688智洁', account='无关企业', day='2027-01-12')
    sale_id = approved(web)
    o = contract(web.state(MONTH), sale_id)
    match = o['deal']['match']
    assert match['state'] == 'none' and not match['selected_id'] and not match['candidates']
    forged = verify_data(o, inquiry_id=other['id'])
    response = web.c.post('/api/command', json=dict(action='verify_deal', data=forged, key=uid()))
    assert response.status_code in (409, 422)
    extra = {'lead_on': '2026-09-20', 'store': '1688君梦', 'client_type': '工程公司'}
    web.cmd('verify_deal', **verify_data(o, inquiry_id='', extra=extra))
    info = contract(web.state(MONTH), sale_id)['deal']
    assert info['match']['verified'] and not info['match']['selected_id']
    assert info['lead_on'] == extra['lead_on'] and info['extra']['store'] == extra['store']
    assert web.totals(MONTH)['converted'] == 0


def test_offline_and_rejected_orders(web):
    first = inquire(web, '1688君如')
    cid = first['customer_id']
    denied = web.cmd('order', **order(customer_id=cid, number='RETURN-ME'))['id']
    web.cmd('review', id=denied, version=1, decision='reject', reason='待补充销售资料')
    offline = approved(web, customer_id=cid, channel='线下开发')
    d = web.state(MONTH)
    assert not any(o['id'] == denied for o in d['contract_orders'])
    assert [d['totals'][k] for k in ('approved', 'sales', 'inquiries')] == [1, 10000000, 0]
    match = contract(d, offline)['deal']['match']
    assert match['state'] == 'offline' and not match['candidates'] and not match['selected_id']
    assert not next(o for o in d['orders'] if o['id'] == offline).get('inquiry_id')


def test_verification_requires_current_table_grant_and_protects_financials(web):
    sale_id = approved(web)
    web.use('S01')
    o = contract(web.state(MONTH), sale_id)
    web.cmd('verify_deal', **verify_data(o), expect=403)
    web.use('P01')
    o = contract(web.state(MONTH), sale_id)
    data = verify_data(o)
    for key, value in [('amount', 1), ('owner_id', 'S02'), ('signed_on', '2027-03-01'), ('lines', [])]:
        web.cmd('verify_deal', **data, **{key:value}, expect=422)
    web.cmd('verify_deal', **verify_data(o, extra={'amount': 1}), expect=422)
    web.launch()
    apply(web, 'ops', contracts='read')
    web.use('P01')
    assert contract(web.state(MONTH), sale_id)['amount'] == 10000000
    web.cmd('verify_deal', **data, expect=403)
    web.launch()
    apply(web, 'ops', contracts='hidden')
    web.use('P01')
    assert not web.state(MONTH)['contract_orders']
    web.cmd('verify_deal', **data, expect=403)


def test_hidden_inquiry_table_cannot_be_queried_or_linked(web):
    web.use('P01')
    first = inquire(web, '1688君如')
    web.launch()
    sale_id = approved(web, customer_id=first['customer_id'])
    apply(web, 'ops', inquiries='hidden')
    web.use('P01')
    d = web.state(MONTH)
    o = contract(d, sale_id)
    match = o['deal']['match']
    assert not d['inquiries'] and not match['candidates'] and not match['selected_id']
    assert match['state'] == 'hidden'
    forged = verify_data(o, inquiry_id=first['id'])
    response = web.c.post('/api/command', json=dict(action='verify_deal', data=forged, key=uid()))
    assert response.status_code in (403, 409, 422)
    assert not contract(web.state(MONTH), sale_id)['deal']['match']['verified']


def test_exact_company_name_and_contact_id_are_distinct_keys(web):
    company = '测试跨年获客设备有限公司'
    first = inquire(web, '1688君梦', account='001127')
    rename(web, first, name=company)
    # Sales entered the billing entity as unit, with a separate customer profile.
    sale_id = approved(web, unit=company)
    o = contract(web.state(MONTH), sale_id)
    match = o['deal']['match']
    assert match['state'] == 'auto' and match['selected_id'] == first['id']
    assert o['deal']['extra']['store'] == '1688君梦'
    assert o['deal']['lead_on'] == '2025-12-18'
    web.cmd('verify_deal', **verify_data(o))
    result = contract(web.state(MONTH), sale_id)
    assert result['deal']['match']['verified'] and result['deal']['match']['selected_id'] == first['id']
    assert result['unit'] == company and result['owner_id'] == 'S01'


def test_invalid_and_future_inquiries_excluded_even_for_same_customer(web):
    invalid = inquire(web, '1688君如', account='已作废账号')
    web.cmd('inquiry_review', id=invalid['id'], version=1, status='无效', reason='误登记')
    future = inquire(web, '1688君如', account='晚于签约的询盘', day='2027-01-17')
    for i, ref in enumerate((invalid, future)):
        sale_id = approved(web, number='EXCLUDED-' + str(i), customer_id=ref['customer_id'])
        match = contract(web.state(MONTH), sale_id)['deal']['match']
        assert not match['selected_id'] and not match['candidates']


def test_late_history_and_post_confirmation_source_change(web):
    first = inquire(web, "1688君如")
    sale_id = approved(web, customer_id=first["customer_id"], channel="待定")
    unique = contract(web.state(MONTH), sale_id)
    assert unique['deal']['match']['selected_id'] == first['id']
    second = inquire(web, "1688君梦", day="2025-12-25")
    web.cmd("verify_deal", **verify_data(unique), expect=409)
    multiple = contract(web.state(MONTH), sale_id)
    assert multiple["deal"]["match"]["state"] == "multiple"
    web.cmd("verify_deal", **verify_data(multiple, inquiry_id=second["id"], channel="1688"))
    inquire(web, "1688智洁", day="2025-12-28")
    saved = contract(web.state(MONTH), sale_id)
    assert saved["deal"]["match"]["selected_id"] == second["id"]
    assert saved["deal"]["match"]["verified"]
    web.cmd("inquiry_store", id=second["id"], version=1, store="1688君如联营", expect=422)
    web.cmd("inquiry_store", id=second["id"], version=1, store="1688君如")
    stale = contract(web.state(MONTH), sale_id)
    assert not stale["deal"]["match"]["verified"] and stale["deal"]["match"]["state"] == "stale"
    assert not stale["deal"]["match"]["selected_id"]
    web.cmd("verify_deal", **verify_data(stale, inquiry_id=second["id"], channel="1688"))
    assert contract(web.state(MONTH), sale_id)["deal"]["extra"]["store"] == "1688君如"
    assert web.totals(MONTH)["sales"] == 10000000


def test_hidden_candidate_is_never_visible_or_chosen_as_unique(web):
    web.use("P01")
    first = inquire(web, "1688君如")
    web.launch()
    other = inquire(web, "1688君梦", day="2025-12-23")
    sale_id = approved(web, customer_id=first["customer_id"])
    web.use("P01")
    row = contract(web.state(MONTH), sale_id)
    m = row["deal"]["match"]
    assert m["state"] == "multiple" and not m["selected_id"]
    assert [c["id"] for c in m["candidates"]] == [first["id"]]
    web.cmd("verify_deal", **verify_data(row, inquiry_id=other["id"]), expect=422)
    web.cmd("verify_deal", **verify_data(row, inquiry_id="", extra={"address":"模拟地址"}))
    result = contract(web.state(MONTH), sale_id)
    assert result["deal"]["match"]["verified"] and not result["deal"]["match"]["selected_id"]
    assert not result["deal"]["lead_linked"] and not result["deal"]["extra"].get("store")
