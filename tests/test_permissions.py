"""Table grants must hold for the UI's snapshot, direct actions, prior drafts and live MCP tokens."""
from backend import ai_access,db
from backend.models import User,uid
from backend.permissions import KEYS
from test_business import order, inquiry
from test_assistant import EXAMPLE,ORDER_FIELDS
from test_identity import agent

def all_levels(level,**exceptions):
    return {k:level for k in KEYS}|exceptions


def test_file_outputs_follow_personal_files_grant(web):
    """Verified script artifacts must not be rejected by a missing table key."""
    with db.Session() as s:
        owner=s.get(User,"U0")
        manager=s.get(User,"B01")
        assert ai_access.permitted(owner,"create_workbook")
        assert ai_access.permitted(owner,"draw_chart")
        assert ai_access.permitted(owner,"write_file")
        assert ai_access.permitted(manager,"create_workbook")

def apply(web,role,**patch):
    p=web.state()['permissions']
    web.cmd("permissions",version=p["version"],roles={role:p["roles"][role]|patch})

def test_policy_atomic_validation_and_audit(web):
    p=web.state()["permissions"]
    assert p["defaults"]==p["roles"] and len(p["tables"])==len(KEYS)
    sales=p["roles"]["sales"]
    for invalid in ({"sales":{}},{"sales":sales|{"daily":"anything"}},{"sales":sales|{"extra":"read"}},
                    {"sales":sales|{"daily":"hidden"},"ops":{"daily":[]}}):
        web.cmd("permissions",version=p["version"],roles=invalid,expect=422)
    web.cmd("permissions",version=p["version"],roles={"other":sales},expect=403)
    assert web.state()["permissions"]==p
    apply(web,"sales",daily="read",clients="hidden")
    web.cmd("permissions",version=p["version"],roles={"sales":sales},expect=409)
    state=web.state()
    assert state["permissions"]["roles"]["sales"]["daily"]=="read"
    assert {a["target"] for a in state["audit"] if a["event"]=="修改表权限"}=={"sales.daily","sales.clients"}
    web.use("S01")
    d=web.state()
    assert "permissions" not in d and set(d["workspace"])=={"name","trial","show_month"}
    assert d["orders"] and not d["customers"] and not d["follows"]
    web.cmd("permissions",version=1,roles={"sales":sales},expect=403)
    web.post('contact',dict(kind='customer',id='C01'),403)
    web.cmd("order",expect=403,**order())

def test_admin_can_grant_business_roles_without_elevating_self(web):
    who=web.cmd("user",name="测试管理员",username="sys-admin",role="admin",team="管理组",
                department_id="management",password=uid())["id"]
    with db.Session.begin()as s:s.get(User,who).must_change=False
    web.use(who)
    p=web.state()["permissions"]
    assert set(p["manageable"])=={"sales","ops","leader","manager","finance"}
    for role in ("admin","owner"):web.cmd("permissions",version=p["version"],roles={role:all_levels("edit")},expect=403)
    apply(web,"finance",clients="edit")
    web.use("F01")
    key=web.cmd("customer",owner_id="S01",date="2027-09-01",name="资料一")["id"]
    assert key in {c["id"] for c in web.state()["customers"]}
    web.cmd("order",expect=403,**order())

def test_all_hidden_all_read_and_owner_recovery(web):
    apply(web,"owner",**all_levels("hidden"))
    d=web.state()
    assert 'admin' in d['rights'] and 'permissions' in d
    for name in ("orders","review_orders","contract_orders","cash_orders","customers","customer_refs","inquiries",
                 "payments","slips","conversions","goals","budgets","drafts","people","details","channels","trend","notes"):
        assert not d[name],name
    assert d["totals"]["sales"]==d["totals"]["inquiries"]==d["totals"]["net_received"]==0
    apply(web,"owner",**all_levels("read"))
    d=web.state()
    assert all(d[k] for k in ("orders","review_orders","contract_orders","cash_orders","customers","inquiries","payments","details","people"))
    for action in ("customer","order","inquiry","inquiry_review","inquiry_store","review","goal","budget","deal",
                   "slip","follow","assign","receipt","allocate","change","draft_save","draft_confirm","table_note"):
        web.cmd(action,expect=403)
    apply(web,"owner",**all_levels("edit"))
    assert web.cmd("order",**order())["id"]

def test_summary_separate_from_transactions_and_scoped_notes(web):
    apply(web,"owner",**all_levels("hidden",manager="edit"))
    d=web.state()
    assert d["people"] and d["totals"]["sales"]==48600000
    assert not any(d[k] for k in ("orders","payments","customers","customer_refs","review_orders","contract_orders","details","cash_orders"))
    web.cmd('table_note',table='manager',month='2027-09',version=0,text="本月说明")
    web.cmd('table_note',table='manager',month='2027-09',version=0,text="已过期",expect=409)
    web.cmd('table_note',table='details',month='2027-09',version=0,text="不可写",expect=403)
    assert web.state()['notes']['manager']['text']=="本月说明"
    assert not web.state("2027-10")["notes"]
    apply(web,"owner",manager="hidden",details="read")
    d=web.state()
    assert d["details"] and not d["notes"] and not d["people"]
    web.use("S01")
    assert not web.state()['notes']

def test_isolated_deals_approval_and_receipt_views(web):
    apply(web,"owner",**all_levels("hidden",contracts="read",cash="read"))
    d=web.state()
    assert not d['orders'] and not d['review_orders']
    assert d["payments"] and d["cash_orders"] and d["contract_orders"]
    assert all(o['status']=="已审核" and "channel" not in o and "note" not in o for o in d['cash_orders'])
    assert all(o["status"]=="已审核" and "payments" not in o and "note" not in o for o in d["contract_orders"])
    apply(web,"owner",**all_levels("hidden",approval="edit"))
    d=web.state()
    assert not d['orders'] and not d['payments'] and not d['contract_orders']
    o=next(x for x in d["review_orders"] if x["status"]=="待审核")
    assert 'deal' not in o and 'inquiry_id' not in o
    web.cmd('review',id=o["id"],version=o["version"],decision="approve")
    web.cmd('deal',id=o["id"],version=o["version"]+1,extra={},expect=403)

def test_existing_login_and_mcp_token_follow_changed_policy(web):
    web.use("S01")
    token=web.post("agent/token",dict(label="模拟接入",days=1,allow_draft=True))["token"]
    from fastapi.testclient import TestClient
    from backend.app import app,UI_ORIGIN
    from conftest import Browser
    assert agent(web,token,"list_orders",month="2027-09")["items"]
    with TestClient(app,base_url=UI_ORIGIN,headers={'X-Junru':'workspace'})as second:
        admin=Browser(second)
        admin.launch()
        apply(admin,"sales",**all_levels("hidden",manager="read",clients="read"))
    assert web.c.get("/api/state").status_code==401
    web.use("S01")
    d=web.state()
    assert d["identity"]["id"]=="S01" and not d["orders"] and d["customers"] and not d["inquiries"]
    agent(web,token,"list_orders",403,month="2027-09")
    agent(web,token,"get_order",403,order_id="O03")
    agent(web,token,"inquiry_summary",403,month="2027-09")
    assert agent(web,token,"sales_summary",month="2027-09")["net_sales"]=="486000.00"
    assert agent(web,token,"search_customers",query="云川")["items"]
    web.post("agent/token",dict(label="越权",allow_draft=True,days=1),403)
    web.cmd("order",expect=403,**order())

def test_revocation_during_draft_and_command_replay(web,scripted_model):
    draft=scripted_model(EXAMPLE,"order",ORDER_FIELDS)
    key=uid()
    web.cmd("order",key=key,**order())
    apply(web,"owner",daily="read")
    assert web.c.get('/api/drafts/'+draft['id']).status_code==200
    web.confirm(draft,expect=403)
    web.cmd("draft_save",id=draft["id"],version=1,records=draft["records"],expect=403)
    web.cmd("order",key=key,expect=403,**order())
    scripted_model(EXAMPLE,"order",ORDER_FIELDS,kind="order",expect=403)
    assert len(scripted_model.calls)==1
    apply(web,"owner",daily="hidden")
    assert web.c.get('/api/drafts/'+draft['id']).status_code==403 and not web.state()['drafts']
    apply(web,"owner",daily="edit",drafts="read")
    web.confirm(draft,expect=403)
    assert web.c.get('/api/drafts/'+draft['id']).status_code==200
    apply(web,"owner",drafts="hidden")
    assert web.c.get('/api/drafts/'+draft['id']).status_code==403
    assert not web.state()["drafts"]

def test_add_sales_edit_scope_and_inquiry_link_revoke(web):
    apply(web,"sales",inquiries="edit",cash="edit",slips="edit")
    web.use("S02")
    assert not web.state()["payments"]
    web.cmd("inquiry",expect=403,**inquiry())
    web.cmd("receipt",number="CROSS",amount="1",posted_on="2027-09-01",payer="模拟",
            splits=[dict(sale_id="O01",amount="1")],expect=403)
    web.cmd("inquiry",**inquiry(owner_id="S02",team="二组"))
    assert len(web.state()["inquiries"])==1
    web.launch()
    apply(web,"ops",inquiries="hidden")
    web.use("P01")
    web.post("slips/stores",dict(name="模拟",channel="1688"),403)
    assert not web.state()["inquiries"]

def test_permission_change_while_model_is_running(web,scripted_model,monkeypatch):
    from backend import assistant,permissions
    def during_request(*args,**kwargs):
        with db.write() as (s,ws):
            owner=s.get(User,"U0")
            p=permissions.editor(owner)
            permissions.save(s,owner,dict(version=p["version"],roles={"owner":p["roles"]["owner"]|{"daily":"read"}}))
        return scripted_model.invoke(*args,**kwargs)
    monkeypatch.setattr(assistant,"invoke",during_request)
    scripted_model(EXAMPLE,"order",ORDER_FIELDS,kind="order",expect=403)
    assert len(scripted_model.calls)==1 and not web.state()["drafts"]

def test_hidden_table_audit_and_indirect_edit(web):
    web.cmd('receipt',number='ONLY-CASH',payer='示例',amount='170.52',posted_on='2027-09-19')
    apply(web,"owner",cash="hidden",contracts="read",manager="hidden",insights="hidden")
    d=web.state()
    assert not d["payments"] and not d["cash_orders"] and not d["trend"]
    assert all(not o['payments'] for o in d['orders'])
    assert not next(item for item in d["audit"] if item["event"]=="登记到账")["detail"]
    web.cmd("order",expect=403,**order(deal={"rate":"10"}))
    web.cmd("order",**order())
