"""Mocked catalog + synthetic business data, exercising the real shop graph."""
import pytest
from agent.extended_schemas import SHOP
from backend import commerce,merchant_tools,playbooks,shop_registry as reg
from backend.core import Rule
from test_agent import provider,post,fn
from test_shop_agent import shop as request,SRC
from test_store_analytics import allow3,platform,STORES
from test_permissions import apply

SHOP_NAME=STORES[0]
NAME="合成工业设备有限公司"
CODE="91340100MA12345678"
ASK="背调"+NAME


def shop(*args,**kw):
    out=request(*args,**kw)
    return out|dict(body="".join(e["text"] for e in out["events"] if e["type"]=="delta"))


def entry(op):
    spec=reg.READS[op]
    return dict(name=op,schema=spec.schema(),store_scoped=True,readonly=False,description="模拟目录")


def row(name=NAME,code=CODE):
    return dict(ent_name="<em>"+name+"</em>",ent_status="在业",legal_name="示例负责人",
                social_credit_code=code,companyId="private-company-id",phone="private-phone")


@pytest.fixture
def marketplace(web,platform,monkeypatch):
    allow3(web)
    platform.tools[:]=[t for t in platform.tools if t["name"] not in reg.READS]
    platform.tools.extend(entry(k) for k in reg.READS)
    platform.tools.append(dict(name="product_cancel_offer",schema={"type":"object"},store_scoped=True,readonly=True,description="删除商品"))
    examples={reg.SEARCH:dict(data={"items":[row()]}),reg.CHECK:dict(data=dict(status="partial",dimensions={
        "basic":dict(status="success",data={"ent_name":NAME,"social_credit_code":CODE,"token":"private-token"}),
        "enforcement":dict(status="empty"),
        "business_abnormal":dict(status="success",data=dict(hits=[{"案号":"示例案号","contact":"private-phone"}]))}))}
    def dispatch(op,**kwargs):
        k=kwargs.get("name")
        if op!="call" or k not in reg.READS:return platform.dispatch(op,**kwargs)
        platform.calls.append(kwargs)
        assert kwargs["shop"] in platform.rows and kwargs["generation"]==platform.generation
        item=examples.get(k,{"data":{"count":8,"phone":"private-phone","cookie":"private-cookie"}})
        if isinstance(item,Rule):raise item
        return item() if callable(item) else item
    monkeypatch.setattr(commerce,"rpc",dispatch)
    return examples


@pytest.mark.parametrize("actor",["U0","P01","B01"])
def test_company_uses_registry_before_reply(web,provider,platform,marketplace,actor):
    if actor!="U0":web.use(actor)
    provider.reply(fn(reg.READ,operation=reg.SEARCH,store=SHOP_NAME,
                      params=dict(query=NAME,pageNo=1,pageSize=5)))
    provider.reply(fn(reg.READ,operation=reg.CHECK,store=SHOP_NAME,
                      params=dict(social_credit_code=CODE,dimensions=list(reg.RISK))))
    provider.reply("本次核实工商资料，部分风险维度暂不可用。")
    out=shop(web,ASK)
    assert out["type"]=="done",str(out)[:700]
    assert [t["name"] for t in platform.calls]==[reg.SEARCH,reg.CHECK]
    assert len(provider.requests)==3
    assert [v["title"] for v in out["steps"] if v.get("tool")]==["搜索企业主体","工商与风险核验"]
    assert platform.calls[0]["args"]==dict(query=NAME,pageNo=1,pageSize=5)
    assert platform.calls[0]["shop"]==platform.calls[1]["shop"]
    assert platform.calls[1]["args"]["social_credit_code"]==CODE
    facts=provider.facts()
    result=facts[-1]["data"]
    assert len(facts)==2 and result["status"]=="partial" and "失信" in result["unavailable"]
    assert result["empty"]==["被执行"] and "示例案号" in str(facts)
    assert "private-" not in str(provider.requests) and "private-" not in str(out)
    assert reg.FIND in provider.tools() and reg.READ in provider.tools()
    assert not {"request_accio_action","product_cancel_offer","read_accio_tool"}&provider.tools()


@pytest.mark.parametrize("kind",["empty","missing","drift","error","no_code","wrong_subject"])
def test_no_evidence_is_not_clean_credit(web,provider,marketplace,platform,kind):
    if kind=="empty":marketplace[reg.SEARCH]={"data":[]}
    if kind=="missing":platform.tools[:]=[r for r in platform.tools if r["name"]!=reg.SEARCH]
    if kind=="no_code":marketplace[reg.SEARCH]={"data":[row(code="")]}
    if kind=="drift":
        next(r for r in platform.tools if r["name"]==reg.SEARCH)["schema"]={"type":"object","properties":{}}
    if kind=="error":marketplace[reg.SEARCH]=commerce.fault("PROVIDER_FAILED")
    if kind=="wrong_subject":marketplace[reg.CHECK]["data"]["dimensions"]["basic"]["data"]["social_credit_code"]="OTHER"
    if any(t["name"]==reg.SEARCH for t in platform.tools):
        provider.reply(fn(reg.READ,operation=reg.SEARCH,store=SHOP_NAME,
                          params=dict(query=NAME,pageNo=1,pageSize=5)))
        provider.reply("本次没有取得可核验结果。")
    else:
        provider.reply("平台查询工具当前不可用。")
    out=shop(web,ASK)
    assert out["type"] in ("done","error"),out
    assert "风险正常" not in out["body"] and "无风险" not in out["body"]
    if kind in ("drift","missing"):assert not any(c["name"]==reg.CHECK for c in platform.calls)


def test_followup_selection_uses_same_account_and_no_repeat_search(web,marketplace,platform,provider):
    marketplace[reg.SEARCH]={"data":{"hits":[row("示例甲企业","91340100MA12345677"),row("示例乙企业")]}}
    provider.reply(fn(reg.READ,operation=reg.SEARCH,store=SHOP_NAME,
                      params=dict(query=NAME,pageNo=1,pageSize=5)))
    provider.reply("找到两个候选，请选择主体。")
    result=shop(web,ASK)
    assert result["type"]=="done"
    assert len(platform.calls)==1
    marketplace[reg.CHECK]["data"]["dimensions"]["basic"]["data"]["ent_name"]="示例乙企业"
    provider.reply(fn(reg.READ,operation=reg.CHECK,store=SHOP_NAME,
                      params=dict(social_credit_code=CODE,dimensions=list(reg.RISK))))
    provider.reply("已核实相应主体的部分资料。")
    out=shop(web,"选第二家",thread_id=result["thread_id"])
    assert out["type"]=="done" and len(platform.calls)==2
    assert platform.calls[-1]["args"]["social_credit_code"]==CODE
    provider.reply("请先说明主体。")
    shop(web,"第二家")
    assert len(platform.calls)==2


def test_lookup_is_not_a_capability_grant(web,platform,marketplace,provider):
    provider.reply(fn(reg.FIND,query="供应商"))
    provider.reply(fn(reg.READ,operation="1688_source_suppliers_infos",store=SHOP_NAME,params={"keyword":"保温","index":1}))
    provider.reply("已有厂商信息。")
    out=shop(web,"搜索保温供应商")
    assert out["type"]=="done",str(out)[:500]
    f=provider.facts()
    assert f[0]["data"]["items"][0]["parameters"]["required"]==["keyword"]
    assert f[1]["data"]["data"]=={"count":8}
    assert len(platform.calls)==1 and "private-" not in str(provider.requests)
    provider.reply("我是业务助手。")
    post(web,"查询平台工具")
    assert reg.READ not in provider.tools() and reg.FIND not in provider.tools()


@pytest.mark.parametrize("association",["found","not_returned"])
def test_buyer_nickname_can_resolve_linked_company_without_leaking_account(web,platform,marketplace,provider,association):
    marketplace[reg.LINK]=(dict(__success__=True,associationStatus="company_found",companyName=NAME,loginId="private-login")
                           if association=="found" else dict(__success__=True,associationStatus="company_not_returned"))
    provider.reply(fn(reg.FIND,query="loginid_to_company"))
    provider.reply(fn(reg.READ,operation=reg.LINK,store=SHOP_NAME,params=dict(loginId="buyer-demo")))
    provider.reply("已核对关联企业。" if association=="found" else "平台未返回该买家的关联企业。")
    out=shop(web,"查买家关联企业")
    assert out["type"]=="done",str(out)[:500]
    discovered=provider.facts()[0]["data"]["items"]
    link=next(item for item in discovered if item["operation"]==reg.LINK)
    assert link["available"] and link["parameters"]["required"]==["loginId"]
    fact=provider.facts()[1]["data"]
    if association=="found":
        assert fact["status"]=="ok" and fact["data"]["companyName"]==NAME
    else:
        assert fact["status"]=="empty" and fact["data"]=={} and "关联企业" in fact["summary"]
    assert [entry["name"] for entry in platform.calls]==[reg.LINK]
    assert platform.calls[0]["args"]==dict(loginId="buyer-demo")
    assert "private-login" not in str(provider.facts())+str(out)


def test_hidden_or_guessed_parameters_and_write_are_never_executed(web,platform,provider,marketplace):
    for op,p in [(reg.CHECK,dict(social_credit_code=CODE,dimensions=["basic"])),
                 ("customer_stats",{"shopLoginId":"other"}),("customer_stats",{"_meta":{"connectId":"fake"}}),
                 ("product_cancel_offer",{}),("cha88_company_report_submit",{"companyId":"guess"})]:
        provider.reply(fn(reg.READ,operation=op,store=SHOP_NAME,params=p))
        provider.reply("不能执行。")
        out=shop(web,"读取数据")
        assert not platform.calls and out["type"]=="done",str(out)[:500]


def test_general_discovery_and_policy_lookup(web,provider,platform,marketplace):
    operation="tool_1688_knowledge_rag_query"
    provider.reply(fn("search_capabilities",query="平台规则"))
    provider.reply(fn(reg.READ,operation=operation,store=SHOP_NAME,params=dict(input="商品规则",limit="5")))
    provider.reply("模拟匹配八项。")
    shop(web,"帮我读平台规则")
    rows=provider.facts()[0]["data"]["items"]
    assert any(item.get("operation")==operation and item.get("available") for item in rows)
    assert [entry["name"] for entry in platform.calls]==[operation]


def test_company_subject_is_carried_into_followup_risk_query(web,provider,platform,marketplace):
    provider.reply(fn(reg.READ,operation=reg.SEARCH,store=SHOP_NAME,
                      params=dict(query=NAME,pageNo=1,pageSize=5)))
    provider.reply(fn(reg.READ,operation=reg.CHECK,store=SHOP_NAME,
                      params=dict(social_credit_code=CODE,dimensions=list(reg.RISK))))
    provider.reply("首轮已核对企业主体和风险维度。")
    first=shop(web,ASK)
    assert len(platform.calls)==2
    before=len(platform.calls)
    provider.reply(fn(reg.READ,operation=reg.CHECK,store=SHOP_NAME,
                      params=dict(social_credit_code=CODE,dimensions=list(reg.RISK))))
    provider.reply("已补查其他风险维度。")
    second=shop(web,"其他维度为啥没有",thread_id=first["thread_id"])
    assert second["type"]=="done",str(second)
    assert len(platform.calls)==before+1,platform.calls
    assert platform.calls[-1]["name"]==reg.CHECK
    assert platform.calls[-1]["args"]["social_credit_code"]==CODE
    assert not any("校验" in str(c) for c in platform.calls[-1:])
