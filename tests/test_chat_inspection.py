"""Tool inspection reads the exact saved business page, never re-executes it."""
import json
from sqlalchemy import select
import pytest
from backend import chat,chat_inspection,commerce,config,db
from backend.models import Draft,uid
from test_agent import provider,fn,ask
from test_commerce import platform
from test_store_analytics import allow3,STORES
from test_shop_agent import shop,DETAIL,DAY,BUYER
from test_skill_grants import grant

SHOP='chat/1688/step'
LEDGER='chat/step'

def handle(step):
    return dict(turn=step["inspect"],step=step["id"])

def tools(reply):
    return [r for r in reply["steps"] if r.get("tool")]

@pytest.mark.parametrize("actor",["P01","B01","U0"])
def test_snapshot_is_click_only_encrypted_and_scoped(web,platform,provider,actor):
    allow3(web)
    web.use(actor)
    provider.reply(fn(DETAIL,store="君如",date=DAY))
    provider.reply(fn(DETAIL,view="messages",buyer_index=1,limit=1,offset=1))
    provider.reply("请打开详情核对。")
    saved=shop(web,"君如店聊天")
    a,b=tools(saved)
    assert a["inspect"]==b["inspect"] and a["id"]!=b["id"]
    history=web.c.get("/api/chat/1688/history").json()
    assert "13800000000" not in str([saved,history])
    assert "请问有现货" not in str([saved,history])
    assert not chat_inspection._LIVE
    count=len(platform.calls)
    before=web.state()["model"]["used"]
    first=web.post(SHOP,handle(a))
    assert first["result"]["total"]==5 and first["result"]["rows"][0][0]==BUYER
    assert first["parameters"]=={"date":DAY,"store":"君如","limit":10}
    assert first["raw_parameters"]["date"]==DAY and "raw_result" in first
    assert "13800000000" not in str(first["raw_result"])
    response=web.c.post("/api/"+SHOP,json=handle(b))
    assert "no-store" in response.headers.get("cache-control","")
    details=response.json()
    assert details["parameters"]==dict(store="君如",date=DAY,view="messages",buyer_id=BUYER,limit=1,offset=1)
    data=details["result"]
    assert data["offset"]==1 and data["total"]==3 and data["rows"]==[[BUYER,"08:15:09","买家","买家",2,"1/1","请问有现货吗？电话 13800000000"]]
    assert data["more"] is True and data["store"]==STORES[0]
    for text in ("private_staff","LOGINID_","sample-shop-","access_token","buyer_index"):
        assert text not in str(details)
    assert web.post(SHOP,handle(b))==details
    assert len(platform.calls)==count and web.state()["model"]["used"]==before
    with db.Session() as s:
        doc=s.get(Draft,a["inspect"])
        assert doc.result and "13800000000" not in json.dumps(doc.result,ensure_ascii=False)
        assert "请问有现货" not in config.decrypt(doc.payload_enc)
    web.post(LEDGER,handle(a),404)
    web.post(SHOP,handle(a)|{"step":"1"},404)
    web.post(SHOP,handle(a)|{"step":"1.0"},422)
    web.post(SHOP,handle(a)|{"store":"智洁"},422)
    web.post(SHOP,handle(a)|{"turn":uid()},404)
    web.use("B01" if actor=="U0" else "U0")
    web.post(SHOP,handle(b),404)
    web.use("S01")
    web.post(SHOP,handle(b),403)
    web.use(actor)
    web.post("chat/1688/delete",{"id":saved["thread_id"]})
    web.post(SHOP,handle(b),404)
    with db.Session() as s:
        doc=s.get(Draft,a["inspect"])
        assert doc.result is None and not doc.payload_enc


def test_revoke_shared_shop_prevents_reading_archived_rows(web,platform,provider):
    allow3(web)
    provider.reply(fn(DETAIL,store="君如",date=DAY))
    provider.reply("完成。")
    msg=shop(web,"君如询盘")
    ref=handle(tools(msg)[0])
    assert web.post(SHOP,ref)["result"]["rows"]
    commerce.manage(STORES[0],commerce.load()["version"],"share",shared=False)
    web.post(SHOP,ref,404)


def test_parallel_results_are_bound_to_exact_step_not_ordinal(web,platform,provider):
    allow3(web)
    provider.reply(*(fn("shop_1688_ad_items",store=name,start=DAY,end=DAY) for name in STORES))
    provider.reply("已查。")
    msg=shop(web,"比较三店广告")
    start={e["step"]["id"]:e["step"] for e in msg["events"] if e["type"]=="step" and e["step"].get("tool") and e["step"]["status"]=="running"}
    for step,name in zip(tools(msg),STORES,strict=True):
        assert handle(step)==handle(start[step["id"]])
        detail=web.post(SHOP,handle(step))
        assert detail["parameters"]==dict(store=name,start=DAY,end=DAY)
        assert detail["status"]=="done" and detail["result"]["store"]==name


def test_business_history_tool_data_is_not_raw_and_rechecks_access(web,provider):
    web.use("B01")
    provider.reply(fn("list_orders",customer="云川环保科技"),fn("list_payments",subject="云川环保科技"))
    provider.reply("核对完成。")
    msg=ask(web,"云川环保科技的订单回款")
    calls=tools(msg)
    assert len(calls)==2
    detail=web.post(LEDGER,handle(calls[0]))
    assert detail["parameters"]["customer"]=="云川环保科技"
    assert detail["result"]["signed_amount"]=="128000.00"
    assert "JR-2709-006" in str(detail)
    assert all(k not in str(detail) for k in ("customer_id","order_id","phone","address","seller_id","user_id","payload_enc","api_key"))
    assert web.post(LEDGER,handle(calls[1]))["result"]["net_received"]=="48000.00"
    web.launch()
    web.post(LEDGER,handle(calls[0]),404)
    grant(web,users={"B01":{"query":False}})
    web.use("B01")
    web.post(LEDGER,handle(calls[0]),403)


def test_business_store_aliases_do_not_gain_original_access(web,platform,provider):
    allow3(web)
    provider.reply(fn(DETAIL,store="君如",date=DAY))
    provider.reply("可见的询盘。")
    msg=ask(web,"君如询盘明细")
    ref=handle(tools(msg)[0])
    detail=web.post(LEDGER,ref)
    assert detail["result"]["rows"][0][0]=="买家 01"
    assert BUYER not in str(detail)
    web.post(SHOP,ref,404)
    commerce.manage(STORES[0],commerce.load()["version"],"share",shared=False)
    web.post(LEDGER,ref,403)


def test_error_details_and_rejected_input_do_not_leak_request(web,provider):
    provider.reply(fn("sales_summary",month="2027-09",password="raw-test-value"))
    provider.reply("查询条件有误。")
    msg=ask(web,"查本月业绩")
    step=tools(msg)[0]
    assert step["status"]=="error"
    detail=web.post(LEDGER,handle(step))
    assert detail["status"]=="error" and detail["result"] is None and detail["error"]
    assert not detail["parameters"] and "raw-test-value" not in str(detail)


def test_record_is_not_readable_after_source_changes_owner(web,provider):
    from backend.models import Sale
    web.use("S01")
    provider.reply(fn("list_orders",customer="云川环保科技"))
    provider.reply("核对完成。")
    msg=ask(web,"云川环保科技的订单")
    ref=handle(tools(msg)[0])
    assert web.post(LEDGER,ref)["status"]=="done"
    with db.Session.begin() as s:
        row=s.scalar(select(Sale).where(Sale.number=="JR-2709-006"))
        row.owner_id="S02"
    web.post(LEDGER,ref,404)


def test_large_turn_keeps_details_out_of_the_history_body(web,platform,provider,monkeypatch):
    from backend import shop_ads
    from test_ad_alias_recovery import customer
    allow3(web)
    # Request sixty actual pages. Pages already delivered in full are reused.
    rows=[customer(DAY.replace("-",""),n+1,1,1)|{"计划名称":f"计划 {n}"} for n in range(60)]
    monkeypatch.setattr(shop_ads.sa,"ad_read",lambda *args:rows)
    provider.reply(*(fn("shop_1688_ad_plans",store="君如",start=DAY,end=DAY,offset=n,limit=1) for n in range(60)))
    provider.reply("核对完成。")
    msg=shop(web,"逐页核对计划")
    calls=tools(msg)
    assert len(calls)==60
    assert [s["summary"].split(" · ")[-1] for s in calls]==[f"第 {n}–{n} 条，共 60 条" for n in range(1,61)]
    assert web.post(SHOP,handle(calls[-1]))["parameters"]["offset"]==59
    with db.Session() as s:
        doc=s.get(Draft,calls[0]["inspect"])
        assert set(doc.result)=={"batch", *("s"+c["id"] for c in calls)} and len(doc.payload_enc)<64000
        saved=chat.decode_turn(doc.payload_enc)
        assert "parameters" not in str(saved["steps"])
        assert saved["batch"]["tables"][0]["count"]==60 and "rows" not in saved["batch"]["tables"][0]
        assert "计划 59" not in doc.result["batch"]


def test_existing_summary_still_loads_without_any_snapshot(web,provider):
    provider.reply(fn("sales_summary",month="2027-09"))
    provider.reply("九月。")
    result=ask(web,"九月销售")
    step=tools(result)[0]
    with db.Session.begin() as s:
        doc=s.get(Draft,step["inspect"])
        old=chat.decode_turn(doc.payload_enc)
        for row in old["steps"]:row.pop("inspect",None)
        doc.payload_enc=chat.encode_turn(old)
        doc.result=None
    prior=web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]
    assert tools(prior)[0]["summary"]==step["summary"] and "inspect" not in tools(prior)[0]
    web.post(LEDGER,handle(step),404)


def test_saved_step_binding_rejects_another_result_and_opaque_metadata(web,provider):
    provider.reply(fn("sales_summary",month="2027-08"),fn("sales_summary",month="2027-09"))
    provider.reply("核对完成。")
    one,two=tools(ask(web,"对比八月和九月"))
    with db.Session.begin() as s:
        doc=s.get(Draft,one["inspect"])
        index="s"+one["id"]
        doc.result={**doc.result,index:doc.result["s"+two["id"]]}
    web.post(LEDGER,handle(one),404)
    assert web.post(LEDGER,handle(two))["parameters"]["month"]=="2027-09"


def test_displayed_execution_omits_source_code_credentials_uploads_and_control_data():
    from types import SimpleNamespace
    archive=chat_inspection.Archive("U0","scope",False,"")
    for name,args,data in [
        ("run_python",dict(code="private-code",data_json="private-input"),dict(stdout="private-out",engine="demo")),
        ("read_file",dict(file_id="private-file",offset=1),dict(text="private-content",total=1)),
        ("load_skill",dict(id="private-skill"),dict(title="示例",guide="private-instructions",tools=["private-tool"])),
        ("write_file",dict(name="示例",content="private-text"),dict(name="示例",kind="txt",file_id="private-key")),
    ]:
        job=SimpleNamespace(name=name,args={**args,"token":"private-credential"},data=data,targets={})
        inputs=chat_inspection.parameters(job,archive.shop)
        output=chat_inspection.public_result(job,archive.shop,set())
        assert "private-" not in str([inputs,output])


def test_raw_tool_inspection_is_available_but_redacted():
    from backend.chat_inspection import raw_public
    result=raw_public({"query":"高豪约", "token":"secret", "rows":[["private phone"]],
                       "customer_id":"internal-id", "summary":"可展示"})
    assert result["query"]=="高豪约" and result["summary"]=="可展示"
    assert "token" not in result and "rows" not in result
    assert "customer_id" not in result and "secret" not in str(result)
