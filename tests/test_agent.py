
"""Model-only conversation behavior, independent from the demo provider used for browser checks."""
import json
import pytest
from backend import chat_model,db
from backend.core import Rule
from backend.models import Draft,uid,User
from sqlalchemy import select


def post(web,text="你好",status=200,**kwargs):
    policy=web.state()["model"]
    d=dict(month="2027-09",thread_id="",skill="",text=text,key=uid(),policy=[
        policy["id"],policy["version"],policy.get("provider_version",0)])|kwargs
    r=web.c.post("/api/chat/stream",json=d)
    assert r.status_code==status,(r.status_code,r.text[:80])
    if status!=200:return r.json()
    return [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]


def ask(web,text="你好",**kwargs):
    events=post(web,text,**kwargs)
    assert events[-1]["type"]=="done",events[-1]
    start=max([i for i,e in enumerate(events) if e["type"]=="reset"] or [0])
    return events[-1]|dict(body="".join(i["text"] for i in events[start:] if i["type"]=="delta"),events=events)


def fn(name,**args):return ("call",dict(name=name,arguments=args))


@pytest.fixture
def provider(web,scripted_model,monkeypatch):
    class Agent:
        def __init__(self):
            self.requests=[]
            self.outputs=[]
        async def stream(self,p,model,messages,tools=None,streaming=True):
            self.requests.append(dict(messages=messages,tools=tools,streaming=streaming))
            assert self.outputs,"Unexpected request"
            for event in self.outputs.pop(0):
                if isinstance(event,Exception):raise event
                if isinstance(event,str):yield "text",event
                else:yield event
        def reply(self,*events):
            self.outputs.append(events)
        def tools(self,n=-1):
            return {t["function"]["name"] for t in self.requests[n]["tools"] or []}
        def facts(self,n=-1):
            return [json.loads(m["content"]) for m in self.requests[n]["messages"] if m["role"]=="tool"]
    stub=Agent()
    monkeypatch.setattr(chat_model,"stream",stub.stream)
    return stub


def test_no_local_route_when_model_unassigned_or_offline(web):
    assert post(web,"本月回款",409)["code"]=="MODEL_REQUIRED"
    assert post(web,"本月回款",409,consent=False)["code"]=="STALE_VERSION"
    assert web.c.get("/api/chat/history").json()==dict(threads=[])


def test_remote_always_first_and_only_one_answer(web,provider):
    q="云川环保科技的订单情况，以及回款情况"
    provider.reply("等一下。",fn("list_orders",subject="云川环保科技"),fn("list_payments",subject="云川环保科技"))
    provider.reply("签约 **12.8 万**，","回款 4.8 万，","未收 8 万。")
    res=ask(web,q)
    assert res["body"]=="签约 **12.8 万**，回款 4.8 万，未收 8 万。"
    assert len(provider.requests)==2 and provider.requests[0]["messages"][-1]==dict(role="user",content=q)
    assert [s.get("kind") for s in res["sources"]]==["order","receipt"]
    assert [s["tool"] for s in res["steps"] if s.get("tool")]==["list_orders","list_payments"]
    a,b=provider.facts()
    assert a["data"]["signed_amount"]=="128000.00" and b["data"]["net_received"]=="48000.00"
    assert all(x not in str(provider.facts()) for x in ("JR-2709","C08","EX-R09","云川","phone","林晓","328000.00"))
    for step in res["steps"]:
        statuses=[e["step"]["status"] for e in res["events"] if e["type"]=="step" and e["step"]["id"]==step["id"]]
        assert statuses==["running","done"] and step["duration_ms"]>0
    from agent.extended_schemas import REPORTS,SHOP
    assert not ({"create_order_draft","create_inquiry_draft","create_slip_draft","download_file","read_file","list_files"}&provider.tools())
    assert set(REPORTS)|set(SHOP)|{"create_workbook","draw_chart","write_file","run_python"}<=provider.tools()
    assert web.state()["model"]["used"]==2
    with db.Session() as s:
        saved=s.scalar(select(Draft).where(Draft.kind=="chat_turn"))
        assert saved and "云川" not in saved.payload_enc


def test_context_stays_in_thread_and_inherits_period(web,provider):
    provider.reply(fn("list_payments",month="2027-09",customer="云川环保科技"))
    provider.reply("已收 4.8 万。")
    initial=ask(web,"云川环保科技9月回款")
    provider.reply(fn("receivables"))
    provider.reply("还差 8 万。")
    follow=ask(web,"还差多少？",thread_id=initial["thread_id"],month="2027-08")
    content=str(provider.requests[-2]["messages"])
    assert "云川环保科技9月回款" in content and "已收 4.8 万。" in content
    assert provider.facts()[0]["data"]["receivable"]=="80000.00"
    assert "2027-09" in provider.facts()[0]["data"]["start"]
    provider.reply(fn("list_payments",month="2027-08"))
    provider.reply("8 月没有匹配回款。")
    again=ask(web,"上个月呢",thread_id=follow["thread_id"])
    assert provider.facts()[0]["data"]["scoped"] and provider.facts()[0]["data"]["total"]==0
    provider.reply(fn("cash_summary",scope="all",scope_quote="全公司"))
    provider.reply(fn("cash_summary",scope="all",scope_quote="全公司",month="2027-09"))
    provider.reply("32.8 万。")
    ask(web,"全公司9月净到账",thread_id=again["thread_id"])
    assert provider.facts()[0]["success"] is False
    assert provider.facts()[1]["data"]["net_received"]=="328000.00"
    provider.reply("你好。")
    ask(web)
    assert "云川" not in str(provider.requests[-1])
    web.use("S02")
    assert not web.c.get("/api/chat/history").json()["threads"]
    post(web,"上月呢？",404,thread_id=initial["thread_id"])


def test_named_scope_missing_stops_broad_query(web,provider):
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply("请确认这位客户。")
    r=ask(web,"云川环保科技的回款")
    assert not r["sources"] and "328000.00" not in str(provider.requests)
    assert not provider.facts()[0]["success"] and not provider.tools()


def test_no_answer_on_provider_failure_and_no_fallback(web,provider):
    provider.reply(fn("sales_summary"))
    provider.reply(Rule("服务中断",502))
    res=post(web,"9月销售目标")
    assert res[-1]["type"]=="error" and "服务中断" in res[-1]["message"]
    assert "486,000" not in str(res) and not web.c.get("/api/chat/history").json()["threads"]


def test_same_name_uses_a_natural_followup_not_a_picker(web,provider):
    from backend.models import Customer
    with db.Session.begin() as s:
        s.add(Customer(id="C88",name="云川环保科技",owner_id="S02",team="二组",source="1688",acquired_on="2027-09-11"))
    provider.reply(fn("list_orders",customer="云川环保科技"))
    provider.reply("是 1. 【候","选1】 还是 2. 【候选2】？")
    res=ask(web,"云川环保科技的订单")
    assert not res["sources"] and "choices" not in res and "林晓" in res["body"] and "方晴" in res["body"]
    assert "林晓" not in str(provider.requests)
    provider.reply(fn("list_orders",candidate=1))
    provider.reply("签了 12.8 万。")
    ask(web,"第一位",thread_id=res["thread_id"])
    assert provider.facts()[0]["data"]["signed_amount"]=="128000.00" and "林晓" not in str(provider.requests)


def test_tool_permission_and_stream_guard(web,provider,monkeypatch):
    web.use("F01")
    provider.reply(fn("list_orders"))
    res=post(web,"查订单")
    assert res[-1]["type"]=="error" and {"cash_summary","list_payments","get_payment","list_allocations","cash_balance","list_cash_pool","write_file","create_workbook","draw_chart"}<=provider.tools()
    from backend import ai_access
    async def revoke(*a,**kw):
        with db.write() as(s,w):
            owner=s.get(User,"U0")
            ai_access.save(s,owner,dict(version=0,users={"F01":{"chat":False}}))
        yield "text","不能泄漏"
    monkeypatch.setattr(chat_model,"stream",revoke)
    r=post(web)
    assert r[-1]["type"]=="error" and "不能泄漏" not in str(r)


def test_model_only_compatibility_for_non_native_endpoints(web,provider):
    err=chat_model.Unsupported(400);err.option="tools"
    provider.reply(err)
    provider.reply('{"calls":[{"name":"sales_summary","arguments":{"month":"2027-09"}}]}')
    provider.reply("48.6 万。")
    r=ask(web,"帮我看下上次会里说的销售额")
    assert r["body"]=="48.6 万。" and len(provider.requests)==3
    assert not provider.tools() and "486000.00" in str(provider.requests[-1]["messages"])



def test_follow_up_contract_by_ordinal_survives_reload_without_id_disclosure(web,provider):
    provider.reply(fn("list_orders",month="2027-09",limit=2))
    provider.reply("从新到旧是【合同1】和【合","同2】。")
    first=ask(web,"9月最近两笔订单")
    assert "JR-2709-" in first["body"]
    order_id=first["sources"][1]["id"]
    assert len(web.c.get("/api/chat/history").json()["threads"])==1
    provider.reply(fn("get_order",external_no="【合同2】"))
    provider.reply("第二笔是【合同2】。")
    second=ask(web,"第二笔呢？",thread_id=first["thread_id"])
    assert second["sources"][0]["id"]==order_id
    assert "JR-2709-" not in str(provider.requests)
    assert "last_rows" in str(provider.requests[-1])
    assert first["sources"][1]["title"] in second["body"]


def test_follow_up_payment_number_is_a_masked_alias(web,provider):
    provider.reply(fn("list_payments",limit=2))
    provider.reply("有两笔。")
    first=ask(web,"9月最新两条回款流水")
    provider.reply(fn("get_payment",number="【流水2】"))
    provider.reply("第二笔是【流水2】。")
    follow=ask(web,"第二笔详情",thread_id=first["thread_id"])
    assert first["sources"][1]["id"]==follow["sources"][0]["id"]
    assert first["sources"][1]["title"] in follow["body"]
    assert "EX-R" not in str(provider.requests)


def test_switch_model_disallows_stale_payload_and_old_text(web,provider):
    provider.reply("旧消息。")
    first=ask(web,"这段对话在原模型里")
    model=web.state()["model"]
    stale=[model["id"],model["version"],model["provider_version"]]
    config=web.cmd("provider",name="新测试模型",base_url="https://example.invalid/v1",models=["new-model"],api_key=uid())
    web.cmd("rule",scope="global",scope_id="all",mode="remote",provider_id=config["id"],model="new-model",version=model["version"])
    post(web,"继续",409,thread_id=first["thread_id"],policy=stale)
    provider.reply("新模型。")
    ask(web,"继续",thread_id=first["thread_id"])
    assert "这段对话在原模型里" not in str(provider.requests[-1])
    assert "旧消息" not in str(provider.requests[-1])



def test_model_search_then_use_resolved_object_or_stop_if_not_found(web,provider):
    provider.reply(fn("find_subjects",query="云川环保科技"))
    provider.reply(fn("list_orders"),fn("list_payments"))
    provider.reply("已核对。")
    response=ask(web,"云川环保科技的订单及回款")
    facts=provider.facts()
    assert [r["tool"] for r in facts]==["find_subjects","list_orders","list_payments"]
    assert facts[1]["data"]["signed_amount"]=="128000.00"
    assert facts[2]["data"]["net_received"]=="48000.00"
    provider.reply(fn("find_subjects",query="查无企业"),fn("sales_summary"))
    provider.reply("请再核对名字。")
    result=ask(web,"查无企业的业绩",thread_id=response["thread_id"])
    assert len(provider.facts())==1 and provider.facts()[0]["data"]["total"]==0
    assert all(x["tool"]!="sales_summary" for x in result["sources"])


def test_pending_name_resolved_by_owner_words(web,provider):
    from backend.models import Customer
    with db.Session.begin() as s:
        s.add(Customer(id="C88",name="云川环保科技",owner_id="S02",team="二组",source="1688",acquired_on="2027-09-11"))
    provider.reply(fn("find_subjects",query="云川环保科技",limit=1))
    provider.reply("是【候选1】还是【候选2】？")
    result=ask(web,"查云川环保科技的合同")
    assert "林晓" in result["body"] and "方晴" in result["body"]
    provider.reply(fn("list_orders",candidate=1))
    provider.reply("已查到。")
    ask(web,"林晓跟进的那位",thread_id=result["thread_id"])
    assert '"matches_reply":true' in provider.requests[-2]["messages"][0]["content"]
    assert provider.facts()[0]["data"]["signed_amount"]=="128000.00"


def test_two_short_sessions_resume_only_their_own_context(web, provider):
    provider.reply(fn("list_payments",month="2027-09",customer="云川环保科技"))
    provider.reply("已收 4.8 万。")
    first=ask(web,"云川环保科技9月回款")["thread_id"]
    provider.reply("可以。")
    second=ask(web,"帮忙润色一段文字")["thread_id"]
    assert first!=second
    assert "云川" not in str(provider.requests[-1])
    provider.reply(fn("receivables"))
    provider.reply("还差 8 万。")
    ask(web,"还差多少",thread_id=first)
    assert "润色" not in str(provider.requests[-2])
    assert provider.facts()[0]["data"]["receivable"]=="80000.00"
    provider.reply("好的。")
    ask(web,"语言简单点",thread_id=second)
    prompt=str(provider.requests[-1]["messages"])
    assert "润色" in prompt and "云川" not in prompt and "还差" not in prompt
    threads=web.c.get("/api/chat/history").json()["threads"]
    assert {t["id"]:len(t["messages"]) for t in threads}=={first:2,second:2}


def test_memory_is_a_window_not_a_turn_limit(web, provider):
    thread=""
    for i in range(9):
        provider.reply("本轮答复"+str(i))
        msg=ask(web,"独立问题"+str(i),thread_id=thread)
        thread=thread or msg["thread_id"]
        assert thread==msg["thread_id"]
        sent=[m["content"] for m in provider.requests[-1]["messages"] if m["role"]=="user"]
        assert sent==["独立问题"+str(n) for n in range(max(0,i-6),i+1)]
    assert len(web.c.get("/api/chat/history").json()["threads"][0]["messages"])==9



def test_live_activity_current_step_append_then_reply_then_persist(web,provider):
    provider.reply(("progress","先查签约"),("progress","的订单。"),
                   fn("list_orders",customer="云川环保科技",progress="核对订单"),
                   fn("list_payments",subject="云川环保科技",progress="核对回款"))
    provider.reply(("progress","比对到账记录"),"已收","四万八千元。")
    result=ask(web,"云川环保科技的订单和回款")
    events=result["events"]
    notes=[e for e in events if e["type"]=="progress"]
    assert notes[0]["id"]==notes[1]["id"] and notes[1]["id"]!=notes[2]["id"]
    assert [e["text"] for e in notes]==["先查签约","的订单。","比对到账记录"]
    ticks=[e["step"] for e in events if e["type"]=="step" and e["step"].get("tool")]
    assert [(s["tool"],s["status"]) for s in ticks[:2]]==[("list_orders","running"),("list_payments","running")]
    assert ticks[0]["id"]!=ticks[1]["id"]
    assert ticks[0]["caption"]=="核对订单" and ticks[1]["caption"]=="核对回款"
    for step in ticks[:2]:
        assert [(s["tool"],s["status"]) for s in ticks if s["id"]==step["id"]]==[
            (step["tool"],"running"),(step["tool"],"done")]
    marker=next(i for i,e in enumerate(events) if e["type"]=="reply")
    assert events[marker]["duration_ms"]==result["steps"][-1]["reply_ms"]>0
    assert events[marker+1]["type"]=="delta"
    assert result["body"]=="已收四万八千元。"
    assert not any("progress" in c["function"]["arguments"] for m in provider.requests[-1]["messages"] for c in m.get("tool_calls",[]))
    cached=web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]
    assert cached["answer"]==result["body"] and cached["steps"]==result["steps"]
    assert cached["steps"][-1]["caption"]=="比对到账记录"


def test_no_progress_packet_markup_or_invalid_label_in_transcript(web,provider):
    provider.reply(("progress","<think>silent</think>"),("progress","x"*200),
                   fn("cash_summary", progress="<script>untrusted</script>"))
    provider.reply("已核对。")
    result=ask(web,"本月回款")
    assert not any(word in str(result) for word in ("untrusted","silent","xxxx"))
    assert "caption" not in result["steps"][-2]
    assert result["body"]=="已核对。"


def test_preamble_reset_only_keeps_final_response_time(web,provider):
    provider.reply("准备查看。",fn("sales_summary"))
    provider.reply("已查到。")
    result=ask(web,"9 月签约额")
    phases=[e["type"] for e in result["events"] if e["type"] in ("reply","delta","reset")]
    assert phases==["reply","delta","reset","reply","delta"]
    assert result["body"]=="已查到。"
    assert sum("reply_ms" in s for s in result["steps"])==1 and result["steps"][-1]["reply_ms"]>0
