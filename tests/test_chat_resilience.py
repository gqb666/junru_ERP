"""Simulated models, real SSE, catalog permissions, encrypted history and workbook downloads."""
import json
import random
import pytest
from sqlalchemy import select

from backend import chat,chat_model,chat_inspection,config,db,playbooks
from backend.core import Rule
from backend.models import Draft
from test_agent import ask,fn,post,provider
from test_chat_inspection import handle,tools
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3
from test_workbook_layout import photos,QUESTION,TITLE,COLUMNS,ROWS,inspect
from test_chat_model import service,delta,collect,encode,TOOLS,fn as native_call


@pytest.mark.parametrize("channel,reference",[
    ("agent1688","guide:xlsx"),("agent1688","Excel 工作簿"),("agent1688","/Excel"),
    ("chat","Excel工作簿"),("chat","guide:xlsx"),("chat","XLSX")])
def test_visible_guide_resolves_from_chat_display_name(web,provider,platform,channel,reference):
    allow3(web)
    web.use("P01")
    send=shop if channel=="agent1688" else ask
    provider.reply(fn("search_skills",query="Excel"))
    provider.reply(fn("load_skill",id=reference))
    provider.reply("制表方法已就绪。")
    result=send(web,"能帮我按图片制表吗")
    assert result["type"]=="done" and provider.facts()[-1]["data"]["id"]=="xlsx"
    key="chat/1688/step" if channel=="agent1688" else "chat/step"
    detail=web.post(key,handle(tools(result)[-1]))
    assert detail["parameters"]=={"skill_title":"Excel 工作簿"}
    assert "worksheets" not in str(detail)


def test_three_images_missing_optional_guide_then_correct_and_export(web,platform,provider):
    allow3(web)
    provider.reply(fn("search_skills",query="未匹配的技能"))
    provider.reply(fn("list_1688_stores"))
    provider.reply(fn("search_skills",query="Excel"))
    provider.reply(fn("load_skill",id="made-up-worksheet-guide"))
    provider.reply(fn("load_skill",id="guide:xlsx"))
    provider.reply(fn("create_workbook",title=TITLE,columns=COLUMNS,rows=ROWS))
    provider.reply("三张表已完成。")
    result=shop(web,QUESTION,**photos(web,"agent1688"))
    assert result["type"]=="done" and "账号或查询权限" not in str(result)
    assert "勿重复相同调用" in provider.requests[4]["messages"][0]["content"]
    steps=tools(result)
    assert steps[3]["recovered"] and steps[4]["status"]=="done"
    err=web.post("chat/1688/step",handle(steps[3]))
    assert err["status"]=="error" and "技能" in err["error"]
    assert "made-up-worksheet-guide" not in str(err)
    files=[s["file_id"] for s in result["sources"] if s.get("file_id")]
    assert len(files)==1
    inspect(web.c.get("/api/work/files/"+files[0]).content)
    record=web.c.get("/api/chat/1688/history").json()["threads"][0]["messages"][0]
    assert len(record["attachments"])==3
    assert web.post("chat/1688/step",handle(tools(record)[3]))==err
    web.use("B01")
    web.post("chat/1688/step",handle(steps[3]),404)


def test_ambiguous_or_missing_skill_must_not_reveal_invisible_guides(web,provider,platform,monkeypatch):
    allow3(web)
    def record(k,cat):
        return dict(id=k,title="投放表",category=cat,summary="说明",guide="只读",tools=[],
                    mode="guide",manual="forbidden-body-"+k,references=[])
    examples=[record("1688-one","1688"),record("1688-two","1688"),record("hidden-hr","人事")]
    monkeypatch.setattr(playbooks,"index",lambda:{x["id"]:x for x in examples})
    for key in ("投放表","hidden-hr","guide:hidden-hr","does-not-exist"):
        provider.reply(fn("load_skill",id=key))
        provider.reply("未发现唯一匹配的技能。")
        result=shop(web,"加载说明")
        assert result["type"]=="done"
        assert not provider.facts()[-1]["success"]
        assert "未匹配到唯一" in provider.facts()[-1]["error"]
    assert "forbidden-body-" not in str(provider.requests)


def test_interrupted_steps_can_be_inspected_but_do_not_become_history(web,provider):
    provider.reply(fn("load_skill",id="xlsx"))
    provider.reply(Rule("模型连接中断",502))
    events=post(web,"读取 Excel 方法")
    assert events[-1]["type"]=="error"
    step=next(e["step"] for e in events if e["type"]=="step" and e["step"].get("tool")=="load_skill")
    assert not chat_inspection._LIVE
    assert web.post("chat/step",handle(step))["result"]["title"]=="Excel 工作簿"
    assert not web.c.get("/api/chat/history").json()["threads"]
    web.use("B01")
    web.post("chat/step",handle(step),404)
    web.launch()
    provider.reply("收到")
    ask(web,"新的问题")
    web.post("chat/step",handle(step),404)


@pytest.mark.parametrize("channel",["agent1688","chat"])
def test_large_text_roundtrip_replay_and_erasure(web,provider,platform,channel):
    allow3(web)
    prefix="chat/1688/" if channel=="agent1688" else "chat/"
    send=shop if channel=="agent1688" else ask
    question="请核对清单"+" 样品"*3200
    rng=random.Random(251)
    answer="清单编号\n"+"\n".join(f"{i}: {rng.getrandbits(100):025x}" for i in range(3600))+"\n完整末行"
    provider.reply(fn("load_skill",id="xlsx"))
    provider.reply(answer[:12000],answer[12000:])
    msg=send(web,question)
    assert msg["type"]=="done"
    step=tools(msg)[0]
    with db.Session() as s:
        doc=s.get(Draft,step["inspect"])
        assert len(doc.payload_enc)<64000 and "turn_v2" in doc.result
        assert "完整末行" not in str(doc.result) and "样品" not in config.decrypt(doc.payload_enc)
    history=web.c.get("/api/"+prefix+"history").json()["threads"]
    first=history[0]["messages"][0]
    assert first["answer"]==answer and first["question"]==question
    assert web.post(prefix+"step",handle(step))["status"]=="done"
    provider.reply("已继续。")
    assert send(web,"刚才的清单呢",thread_id=msg["thread_id"])["type"]=="done"
    assert "清单编号" in str(provider.requests[-1]["messages"])
    web.use("B01")
    assert not web.c.get("/api/"+prefix+"history").json()["threads"]
    web.post(prefix+"step",handle(step),404)
    web.launch()
    web.post(prefix+"delete",dict(id=msg["thread_id"]))
    with db.Session() as s:
        doc=s.get(Draft,step["inspect"])
        assert doc.result is None and not doc.payload_enc
    web.post(prefix+"step",handle(step),404)


def test_wire_metadata_does_not_consume_answer_length(service,monkeypatch):
    monkeypatch.setattr(chat_model,"MAX_BYTES",256)
    service.parts=[delta({"content":"表"})*4000,delta({"content":"结束"},"stop")]
    assert "".join(part for kind,part in collect(service) if kind=="text")=="表"*4000+"结束"
    service.parts=[b"data: "+b"1"*125+b"\n"+b"data: "+b"2"*129+b"\n\n"]
    with pytest.raises(Rule,match="过长"):collect(service)


def test_full_native_workbook_arguments_over_old_limit(service):
    payload={"worksheets":[{"name":"订单","cells":[["明细"*1700] for i in range(40)]}]}
    json_text=json.dumps(payload,ensure_ascii=False)
    service.parts=[delta({"tool_calls":[native_call("monthly",json_text[:10000])]}),
                   delta({"tool_calls":[native_call("",json_text[10000:])]},"tool_calls")]
    assert collect(service,tools=TOOLS)==[("call",{"name":"monthly","arguments":payload})]


@pytest.mark.parametrize("code",[400,413,422,200])
def test_model_limit_is_classified_without_echoing_its_body(service,code):
    service.status=code
    service.parts=[encode({"error":{"code":"context_length_exceeded","message":"private-model-echo"}})]
    with pytest.raises(Rule) as exc:collect(service,tools=TOOLS)
    assert exc.value.code=="CONTEXT_LIMIT" and "private-model-echo" not in str(exc.value)


def test_retry_length_keeps_facts_and_does_not_repeat_a_file(web,provider):
    provider.reply(fn("create_workbook",title="资料",columns=["型号","数量"],rows=[["A",10]]))
    provider.reply("尚未完成",Rule("输出截断",502,"OUTPUT_LIMIT"))
    provider.reply("文件已生成。")
    msg=ask(web,"制作 Excel")
    assert msg["body"]=="文件已生成。" and len(msg["sources"])==1
    assert not provider.tools() and "created" in str(provider.requests[-1]["messages"])
    assert len(web.c.get("/api/work/files").json()["items"])==1
    assert any(e["type"]=="reset" for e in msg["events"])


def test_worksheets_payload_drops_leftover_data_sources_before_render(web,provider):
    page=dict(name="询盘明细",cells=[["账号","数量"],["buyer-1",2]])
    provider.reply(fn("create_workbook",title="询盘",worksheets=[page],columns=["错误"],rows=[["不要使用"]],layout={}))
    provider.reply("文件已生成。")
    msg=ask(web,"把这份询盘做成 Excel")
    assert msg["type"]=="done" and len(msg["sources"])==1
    assert web.c.get("/api/work/files/"+msg["sources"][0]["file_id"]).status_code==200


def test_two_length_errors_after_file_creation_keep_download(web,provider):
    provider.reply(fn("create_workbook",title="资料",columns=["型号","数量"],rows=[["A",10]]))
    provider.reply(chat_model.context_limit())
    provider.reply(chat_model.context_limit())
    msg=ask(web,"制作 Excel")
    assert "可在下方下载" in msg["body"]
    assert len(msg["sources"])==1 and len(provider.requests)==3
    assert web.c.get("/api/work/files/"+msg["sources"][0]["file_id"]).content.startswith(b"PK")


@pytest.mark.parametrize("key",["guide:xlsx","not-a-real-workbook"])
def test_repeating_an_optional_lookup_does_not_turn_off_excel(web,platform,provider,key):
    allow3(web)
    provider.reply(fn("load_skill",id=key))
    provider.reply(fn("load_skill",id=key))
    provider.reply(fn("create_workbook",title="清单",columns=["编码","数量"],rows=[["007",1]]))
    provider.reply("清单已生成。")
    msg=shop(web,"按输入制作 Excel")
    assert msg["type"]=="done" and "create_workbook" in provider.tools(2)
    steps=tools(msg)
    assert [s["tool"] for s in steps]==["load_skill","create_workbook"]
    assert bool(steps[0].get("skipped"))==(key!="guide:xlsx")
    assert len(web.c.get("/api/work/files").json()["items"])==1


def test_context_recovery_drops_protocol_repeats_but_keeps_the_task_and_templates(web,provider,platform):
    allow3(web)
    provider.reply(fn("list_1688_stores"))
    provider.reply(chat_model.context_limit())
    provider.reply(fn("create_workbook",title=TITLE,columns=COLUMNS,rows=ROWS))
    provider.reply("生成成功。")
    reply=shop(web,QUESTION,**photos(web,"agent1688"))
    assert reply["type"]=="done"
    before,after=provider.requests[1:3]
    assert len(config.serialize(after))<len(config.serialize(before))
    assert not any(m["role"]=="tool" for m in after["messages"])
    assert "create_workbook" in provider.tools(2)
    assert [s["tool"] for s in tools(reply)]==["list_1688_stores","create_workbook"]
    content=after["messages"][-1]["content"]
    assert content[0]["text"].endswith(QUESTION) and "1688君如" in content[0]["text"]
    assert len([photo for photo in content if photo["type"]=="image_url"])==3
    assert "header_fill" in after["messages"][0]["content"]


def test_context_overflow_keeps_successful_results_after_skill_search(web,provider):
    provider.reply(fn("search_skills",query="Excel"))
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(chat_model.context_limit())
    provider.reply(chat_model.context_limit())
    answer=ask(web,"查询九月到账并整理表格")
    assert "按到账日" in answer["body"] and "模型未生成文字总结" in answer["body"]
    assert [s["tool"] for s in tools(answer)]==["search_skills","cash_summary"]


def test_truncated_model_query_never_runs_an_incomplete_tool(service):
    service.parts=[delta({"tool_calls":[native_call("monthly",'{"items":[')]},"length")]
    with pytest.raises(Rule) as err:collect(service,tools=TOOLS)
    assert err.value.code=="OUTPUT_LIMIT"


def test_upstream_length_recovery_respects_a_revoked_permission(web,provider):
    provider.reply(fn("load_skill",id="xlsx"))
    provider.reply(Rule("权限已变化",403,"FORBIDDEN"))
    events=post(web,"读取 Excel 技能")
    assert events[-1]["type"]=="error" and len(provider.requests)==2
    states=[e["step"] for e in events if e["type"]=="step" and e["step"].get("tool")]
    assert "inspect" not in states[-1]
    web.post("chat/step",handle(states[0]),404)


def test_overflow_payload_bound_to_its_own_ciphertext():
    def pack(seed):
        rng=random.Random(seed)
        body=dict(question="复核",model="demo",month="2026-12",answer=rng.randbytes(85000).hex(),
                  references=[["client","C12"]],skill="",steps=[],sources=[],prior={},aliases={})
        archive={}
        token=chat.encode_turn(body,archive)
        assert len(token)<64000 and chat.decode_turn(token,lambda:archive["turn_v2"])==body
        return token,archive
    one,_=pack(1)
    _,other=pack(2)
    with pytest.raises(Rule):chat.decode_turn(one,lambda:other["turn_v2"])
    with pytest.raises(Rule):chat.decode_turn(one,lambda:None)


def test_interrupted_snapshot_expires_and_never_retains_photos(web,provider,platform,monkeypatch):
    allow3(web)
    provider.reply(fn("load_skill",id="xlsx"))
    provider.reply(Rule("服务中断",502))
    reply=shop(web,QUESTION,**photos(web,"agent1688"))
    step=next(e["step"] for e in reply["events"] if e["type"]=="step" and e["step"].get("tool"))
    assert reply["type"]=="error" and not chat_inspection._LIVE
    cache=chat_inspection._INTERRUPTED[step["inspect"]][1]
    assert set(cache.blocks)=={"s"+step["id"]} and "Excel" not in str(cache.blocks)
    web.post("chat/1688/step",handle(step))
    web.post("chat/step",handle(step),404)
    expired=chat_inspection.time.monotonic()+chat_inspection._TEMP_SECONDS+1
    from types import SimpleNamespace
    monkeypatch.setattr(chat_inspection,"time",SimpleNamespace(monotonic=lambda:expired))
    web.post("chat/1688/step",handle(step),404)
    assert step["inspect"] not in chat_inspection._INTERRUPTED
