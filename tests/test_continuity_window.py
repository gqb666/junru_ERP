"""Replay checks use only masked synthetic conversations and temporary workbooks."""
import asyncio
from io import BytesIO
from openpyxl import load_workbook
import pytest

from backend import agent_flow, context_compaction as budget
from backend.core import Rule
from test_agent import ask, fn, provider
from test_agent_tasks import local_worker
from backend import programs
from test_langgraph import prepare


def test_constraints_at_end_of_first_question_survive_beyond_six_and_exact_recall(web,provider):
    start="报价规则。" + "原材料取自产地。" * 420 + "排除样机，利润按含税价。"
    provider.reply("已查阅。" + "并保持备注。" * 620 + "约定单价原单位为万元。")
    first=ask(web,start)
    for n in range(7):
        provider.reply("明白。")
        ask(web,f"再保留第{n+1}组标签",thread_id=first["thread_id"])
    provider.reply(fn("read_conversation",section="question",number=1,query="排除样机"))
    provider.reply("换成元，仍排除样机。")
    result=ask(web,"改用元，按最初要求处理。",thread_id=first["thread_id"])
    messages=provider.requests[-2]["messages"]
    assert "排除样机" in str(messages) and "约定单价原单位为万元" in str(messages)
    assert "排除样机" in provider.facts()[0]["data"]["text"]
    assert result["thread_id"]==first["thread_id"]
    provider.reply(fn("read_conversation",section="question",number=1))
    provider.reply("新对话无历史。")
    other=ask(web,"另一个任务")
    assert not provider.facts()[0]["success"]
    assert "排除样机" not in str(provider.requests[-1]) and other["thread_id"]!=first["thread_id"]


def test_oversized_history_is_bounded_and_keeps_last_constraints():
    rows=[{"role":"user","content":"甲"*500000+"按含税额"},{"role":"assistant","content":"【客户1】核对未完成"}]
    for n in range(12):
        rows.extend([{"role":"user","content":"新任务"+str(n)},{"role":"assistant","content":"处理完成"}])
    brief=budget.compact(rows,max_bytes=6500)
    assert budget.size(brief)<=6500 and "按含税额" in str(brief)
    assert "【客户1】" in str(brief) and "新任务11" in str(brief)
    assert len(rows[0]["content"])>500000
    assert all(m["role"]!="system" for m in budget.prompt_history(brief,7000))


def test_rolling_receipt_summary_is_bounded_meterable_and_does_not_replay_ids(web,provider,monkeypatch):
    turn=prepare(web,"处理全部数据，保留售后。")
    monkeypatch.setattr(agent_flow,"MAX_CONTEXT",65536)
    samples=[]
    async def summarize(messages):
        assert [m["role"] for m in messages]==["user"]
        assert budget.size(messages)<65536
        assert "NEVER_FORWARD" not in str(messages)
        samples.append(messages)
        return "核对至最近一期。"
    turn.context_summarizer=summarize
    records=[dict(tool="list_orders",round=i,id="row"+str(i),args={"offset":i},
                  resolved={"customer_id":"NEVER_FORWARD"},
                  result={"success":True,"data":{"text":"备料"*2000+str(i)+"结尾限制"}})
             for i in range(30)]
    records[-1]["result"]={"success":False,"error":"校验失败","location":{"cell":"B16"},"repair_ref":"x7"}
    async def check():
        before=await agent_flow.budgeted_prompt(turn, records, [], False)
        marker=turn.compact_through
        assert marker and samples and turn.kernel_ctx.compacted
        for messages in (before,await agent_flow.budgeted_prompt(turn, records, [], False)):
            assert budget.cost(messages)<65536
            assert "B16" in str(messages) and "x7" in str(messages) and "结尾限制" in str(messages)
            assert "NEVER_FORWARD" not in str(messages)
        assert len(samples)==1 and turn.compact_through==marker
        assert len(records[0]["result"]["data"]["text"])>4000
    asyncio.run(check())


def test_semantic_summary_cannot_swallow_live_revocation():
    async def deny(messages):
        raise Rule("权限已变更",403,"FORBIDDEN")
    with pytest.raises(Rule) as exc:
        asyncio.run(budget.compact_with_model([{"role":"user","content":"资料"*5000}],
                                              summarizer=deny,max_bytes=512))
    assert exc.value.status==403


def test_previous_version_can_be_read_and_changed_without_overwriting_either_file(web,provider,monkeypatch):
    local_worker(monkeypatch, programs.RUNTIME)
    thread=""
    files=[]
    for n in (3,8):
        provider.reply(fn("create_workbook",title="库存",columns=["货号","件数"],rows=[["物料A",n]]))
        provider.reply("库存表已生成。")
        answer=ask(web,"制作库存",thread_id=thread)
        thread=answer["thread_id"]
        files.append(answer["sources"][0]["file_id"])
    provider.reply(fn("read_saved_table",version=2))
    provider.reply(fn("execute_script",source="previous",version=2,code=
        "emit_workbook('改稿.xlsx',[dict(title='改稿',columns=['货号','件数','组'],rows=[r+['南'] for r in data[0]['rows']])])"))
    provider.reply("用第一版补列。")
    out=ask(web,"从上一版补充组别",thread_id=thread)
    assert out["sources"],provider.facts()
    assert provider.facts()[0]["data"]["rows"]==[["物料A",3]]
    assert all(key not in str(provider.requests[-1]) for key in files)
    files.append(out["sources"][0]["file_id"])
    contents=[]
    for key in files:
        blob=web.c.get("/api/work/files/"+key).raise_for_status().content
        book=load_workbook(BytesIO(blob),data_only=True)
        contents.append([r for r in book.active.values if r[0]=="物料A"][0])
        book.close()
    assert contents==[("物料A",3),("物料A",8),("物料A",3,"南")]
