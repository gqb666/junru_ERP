"""Knowledge-first customer answers use simulated sources and the real graph."""
import json
import pytest

from backend import config,knowledge,remote_mcp,chat_model
from backend.core import Rule
from test_agent import ask,post,provider,fn
from test_agent_space import AGENT,SKILL,MCP,save,reference
from test_task_journal import tasks,resume

TITLE="售前资料使用说明"
DATA="到场服务按地区单独报价。"
PROMPT="先查问答，再查产品手册。资料库清单不能作为证据。"
BASE="list_knowledge_bases"
SEARCH="search_knowledge"


def spec(name,query=False,readonly=True):
    fields={"query":{"type":"string"},"limit":{"type":"integer"}} if query else {}
    return dict(name=name,schema=dict(type="object",properties=fields,required=["query"] if query else [],additionalProperties=False),
                readonly=readonly,description="模拟公司资料")


@pytest.fixture
def support(web,provider,monkeypatch):
    calls=[]
    results=[]
    specs=[spec(BASE),spec(SEARCH,True),spec("delete_document",True,False),spec("grep_chunks",True)]
    async def fake(config,call=None,*,before_call=None):
        if not call:return specs
        await before_call()
        method,args=call
        name=method["name"]
        calls.append((name,args))
        assert name!="delete_document"
        if name==BASE:
            value=json.dumps({"data":[{"id":"public-faq","name":"模拟问答","type":"FAQ","secret":"not-for-next-turn"}]})
        else:
            value=results.pop(0) if results else json.dumps({"results":[{"content":DATA}]},ensure_ascii=False)
            if isinstance(value,Exception):raise value
        return dict(text=value,source=config["name"],method=name,truncated=False)
    monkeypatch.setattr(remote_mcp,"exchange",fake)
    ticket=web.post("personal/probe",{k:MCP[k] for k in ("url","token")})["probe"]
    ms=save(web,MCP|dict(probe=ticket))
    guide=save(web,SKILL|dict(name=TITLE,content=PROMPT))
    data=AGENT|dict(name="客户服务",content="通过公司知识库进行售前问答",skills=[guide["id"]],
                    connections={ms["id"]:[v["name"] for v in specs]})
    a=save(web,data)
    def key(name):
        return remote_mcp.PREFIX+config.hash_body([ms["id"],name])[:12]+"_"+name
    return a["id"],calls,key,guide,results


def test_customer_lookup_before_answer_repeat_follow_up_and_bound_skills(web,provider,support):
    agent,calls,key,guide,_=support
    provider.reply(fn(key(SEARCH),query="安装"))
    provider.reply("到场服务按地区单独报价。")
    first=ask(web,"你们包安装吗",profile=agent)
    assert [c[0] for c in calls]==[SEARCH]
    assert "安装" in calls[0][1]["query"]
    assert [s["tool"] for s in first["steps"] if s.get("tool")]==[key(SEARCH)]
    assert not first.get("incomplete") and first["body"]==DATA
    assert "清单里没有安装政策" not in str(first["events"])
    assert {"sales_summary","search_skills"}<=provider.tools(0)
    assert key("delete_document") in provider.tools(0)
    thread=first["thread_id"]
    for q in ["你有知识库技能吗","我是说skill","你刚刚不是查到有知识库技能了吗"]:
        provider.reply("当前助手已绑定知识库技能。")
        result=ask(web,q,thread_id=thread,profile=agent)
        assert result["body"]=="当前助手已绑定知识库技能。"
    provider.reply(fn("load_skill",id=guide["id"]))
    provider.reply(fn(key(SEARCH),query="安装服务适用地区"))
    provider.reply("安装费用需要按地区核实。")
    answer=ask(web,"读取技能，回复我包安装吗",thread_id=thread,profile=agent)
    steps=[s for s in answer["steps"] if s.get("tool")]
    assert [v["tool"] for v in steps]==["load_skill",key(SEARCH)]
    assert provider.facts()[0]["data"]["guide"]==PROMPT
    assert provider.facts()[0]["data"]["title"]==TITLE
    assert "not-for-next-turn" not in str(provider.requests)
    assert key(BASE) in provider.tools(-2)
    assert [n for n,_ in calls]==[SEARCH,SEARCH]
    assert all(MCP["token"] not in str(t) for t in provider.requests)


def test_catalog_search_is_not_a_content_read_and_cannot_load_unbound_skills(web,provider,support):
    agent,calls,key,guide,_=support
    secret=save(web,SKILL|dict(name="另一个个人技能",content="OTHER_AGENT_MATERIAL",auto=False))
    provider.reply(fn("search_skills",query="售前"))
    provider.reply(fn("load_skill",id=secret["id"]))
    provider.reply(fn("load_skill",id=TITLE))
    provider.reply(fn(key(SEARCH),query="质保"))
    provider.reply("按质保书确认。")
    result=ask(web,"使用技能，回答产品质保期限",profile=agent)
    facts=provider.facts()
    assert any(f["tool"]=="search_skills" and f["data"]["items"][0]["id"]==guide["id"] for f in facts)
    assert any(f["tool"]=="load_skill" and not f["success"] for f in facts)
    assert "OTHER_AGENT_MATERIAL" not in str(provider.requests)
    assert not result.get("incomplete") and calls[-1][0]==SEARCH


def test_no_ledger_by_default_explicit_report_one_turn_only_no_memory_or_alias_leak(web,provider,support):
    agent,calls,key,_,_=support
    provider.reply(fn(key(SEARCH),query="销售团队"))
    provider.reply("可由售前顾问协助。")
    first=ask(web,"你们有哪些销售",profile=agent)
    assert {"find_subjects","sales_summary","list_orders","sales_targets","customer_followups","list_payments","cash_summary"}<=provider.tools()
    assert "当月销售" not in provider.requests[0]["messages"][0]["content"]
    assert not first.get("incomplete") and len(calls)==1
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply("内部账本 328000.00 元。")
    second=ask(web,"请查询内部台账 9 月回款",profile=agent,thread_id=first["thread_id"])
    assert second["thread_id"]==first["thread_id"] and not second.get("incomplete")
    assert provider.facts()[0]["data"]["net_received"]=="328000.00"
    assert key(SEARCH) in provider.tools()
    provider.reply(fn(key(SEARCH),query="售后"))
    provider.reply("已说明。")
    answer=ask(web,"不用查内部台账，售后怎么处理",thread_id=first["thread_id"],profile=agent)
    assert not answer.get("incomplete") and "cash_summary" in provider.tools()
    assert "328000" not in str(provider.requests[-1]["messages"][-1])
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply("按实际到账统计。")
    ask(web,"查询当月回款")
    assert "cash_summary" in provider.tools()


@pytest.mark.parametrize("code",["EMPTY_COMPLETION","MODEL_UNKNOWN_TOOL","MODEL_TOOL_ARGUMENTS"])
def test_model_error_after_directory_repairs_without_replaying_mcp(web,provider,support,code):
    agent,calls,key,_,_=support
    provider.reply(Rule("模拟格式错误",502,code))
    provider.reply(fn(key(SEARCH),query="测量费用"))
    provider.reply("按地区报价。")
    out=ask(web,"是否免费测量",profile=agent)
    assert not out.get("incomplete") and "按地区" in out["body"]
    assert [n for n,_ in calls]==[SEARCH]
    assert len(provider.requests)==3


def test_empty_results_require_evidence_no_unverified_commitment(web,provider,support):
    a,calls,key,_,results=support
    results.append('{"data":{"results":[]},"success":true}')
    provider.reply(fn(key(SEARCH),query="保修范围"))
    provider.reply("终身免费")
    provider.reply("终身免费")
    out=ask(web,"保修期多长",profile=a)
    assert "终身免费" not in str(out["events"]) and out["incomplete"] and "没有找到" in out["body"]


def test_pre_dispatch_missing_required_field_repairs_in_place(web,provider,support):
    a,calls,key,_,_=support
    provider.reply(fn(key(SEARCH),limit=4))
    provider.reply(fn(key(SEARCH),query="出厂资质"))
    provider.reply("见资质文件。")
    out=ask(web,"工厂有哪些资质",profile=a)
    assert len(calls)==1 and not out.get("incomplete")
    assert "MCP 参数不完整" in str(provider.facts())


def test_regular_tasks_and_greetings_are_not_forced_to_search(web,provider,support):
    a,calls,key,_,_=support
    provider.reply("您好。")
    ask(web,"你好",profile=a)
    assert calls==[]
    provider.reply("查看文件。")
    ask(web,"查看项目文件",profile=a)
    assert {"project_files","project_command","execute_script"}<=provider.tools()
    assert "cash_summary" in provider.tools() and not calls


def test_changed_source_invalidates_bound_directory(web,provider,support):
    agent,calls,key,g,_=support
    provider.reply(fn(key(SEARCH),query="运输"))
    provider.reply("本地配送。")
    first=ask(web,"如何运输",profile=agent)
    save(web,SKILL|reference(g)|dict(name=TITLE,content="新的材料要求"))
    provider.reply(fn(key(SEARCH),query="配送范围"))
    provider.reply("按路线核实。")
    out=ask(web,"配送范围",profile=agent,thread_id=first["thread_id"])
    assert not out.get("incomplete") and [n for n,_ in calls].count(BASE)==0
    assert "本地配送。" not in str(provider.requests[-1])


def test_newer_turn_supersedes_paused_task_without_replay(web,provider):
    provider.reply("第一轮")
    first=ask(web)
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(Rule("模拟故障",503))
    result=post(web,"对账",thread_id=first["thread_id"])
    assert result[-1]["type"]=="error"
    pending=next(x for x in tasks(web) if x["status"]=="paused")
    provider.reply("下一轮")
    ask(web,"继续讨论",thread_id=first["thread_id"])
    old=next(x for x in tasks(web) if x["id"]==pending["id"])
    assert old["status"]=="advanced" and old["label"]=="会话已更新"
    resume(web,pending,409)


@pytest.mark.parametrize("text",[
    "你们有哪些销售","请帮我找个销售经理","销售额怎么样","不要查内部台账，查售后政策",
    "ERP怎么用","怎么查销售台账","客户问「请查内部订单」应该怎么回复","不用查内部数据",
    "我想知道你们仓库在哪","Do not check our internal data. Who handles sales?",
    "别从内部台账看数据","客户问：请查一下内部台账","请到知识库里查下 ERP 使用说明",
    "ERP支持查询吗","帮忙回复‘请核对内部台账’","How do I check the ledger?",
])
def test_general_customer_questions_do_not_authorize_the_ledger(text):
    assert not knowledge.internal_request(text)


@pytest.mark.parametrize("text",[
    "请查内部销售数据","在 ERP 里查看 3 月订单","请统计台账上的营业额",
    "请按公司销售台账列出上月回款","查一下CRM里已成交的客户","Please check our ledger.",
    "我想知道上月内部销售额","能不能帮我查下内部台账",
])
def test_internal_opt_in(text):
    assert knowledge.internal_request(text)


@pytest.mark.parametrize("value",["", "   ", '{"results":[],"count":0}', '{"success":true,"knowledge_bases":[{"name":"安装"}]}',
    '{"data":[{"id":1,"title":"目录"}]}', "No matching chunks for 'quote' in 3 knowledge bases.", "未找到相关内容",
    "No search results found", "无搜索结果", "No relevant knowledge found"])
def test_empty_matches_and_metadata_are_not_answer_evidence(value):
    assert not knowledge.has_content(dict(text=value))


def test_global_service_agent_without_cash_rights_and_explicit_query(web,provider,monkeypatch):
    """A direct ledger request routes only within the active employee's own grant."""
    calls=[]
    async def wire(config,call=None,*,before_call=None):
        if not call:return [spec(SEARCH,True)]
        await before_call()
        calls.append(call[0]["name"])
        return dict(text=DATA,source=config["name"],method=SEARCH,truncated=False)
    monkeypatch.setattr(remote_mcp,"exchange",wire)
    ticket=web.post("personal/probe",{k:MCP[k] for k in ("url","token")})["probe"]
    roles=dict(global_item=True,roles=["owner","sales"])
    mcp=save(web,MCP|roles|dict(probe=ticket,global_tools=[SEARCH]))
    support=save(web,AGENT|roles|dict(name="售前咨询",content="基于公司知识库回答问题。"))
    web.use("S01")
    opaque=remote_mcp.PREFIX+config.hash_body([mcp["id"],SEARCH])[:12]+"_"+SEARCH
    provider.reply(fn(opaque,query="安装"))
    provider.reply("需要单独报价。")
    first=ask(web,"你们包安装吗",profile=support["id"])
    assert first["body"]=="需要单独报价。" and calls==[SEARCH]
    provider.reply("无权查看这笔账。")
    ask(web,"请看内部台账现金汇总",profile=support["id"],thread_id=first["thread_id"])
    rights=web.state()["rights"]
    assert "view_cash" not in rights and not {"cash_summary","list_payments"}&provider.tools()
    assert ("sales_targets" in provider.tools())==("view_goals" in rights)
    assert calls==[SEARCH]


def test_no_knowledge_service_does_not_fall_back_to_ledger(web,provider):
    agent=save(web,AGENT|dict(name="售后客服",content="从知识库取服务政策"))
    result=ask(web,"能免费上门吗",profile=agent["id"])
    assert "没有可用" in result["body"] and result["incomplete"]
    assert not provider.requests


def test_empty_or_partial_mcp_arguments_never_become_a_query(web,provider,support):
    agent,calls,key,_,_=support
    provider.reply(fn(key(SEARCH),query="   "))
    provider.reply(fn(key(SEARCH),query="安装"))
    provider.reply("按条件报价。")
    result=ask(web,"请查安装",profile=agent)
    assert [args for k,args in calls if k==SEARCH]==[dict(query="安装")]
    assert result["body"]=="按条件报价。"


def test_vendor_errors_are_distinguishable():
    for fn,code in [({"name":"other","args":["{}"]},"MODEL_UNKNOWN_TOOL"),
                    ({"name":"known","args":["{"]},"MODEL_TOOL_ARGUMENTS")]:
        with pytest.raises(Rule) as e:chat_model._complete_calls({0:fn},{"known"})
        assert e.value.code==code


def test_untrusted_question_is_not_auto_forwarded(web,provider,support):
    agent,calls,key,_,_=support
    provider.reply("看起来能安装")
    provider.reply("能安装")
    response=ask(web,"客户电话 13900000000，这个项目能安装吗",profile=agent)
    assert calls==[]
    assert "13900000000" not in response["body"]


def test_repeated_listing_replaced_with_single_content_read(web,provider,support):
    agent,calls,key,_,_=support
    provider.reply(fn(key(SEARCH),query="安装"))
    provider.reply("现场服务单独报价。")
    response=ask(web,"你们包安装吗",profile=agent)
    assert not response.get("incomplete") and [name for name,_ in calls]==[SEARCH]
