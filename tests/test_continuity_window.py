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


def test_model_can_reopen_same_name_thumbnails_by_turn_without_automatic_disclosure(web, provider):
    from backend.models import uid
    from test_chat_uploads import enable_vision, photo, stage, SOURCES
    enable_vision()
    threads = []
    previews = []
    for n in (0, 1):
        key = uid()
        preview = photo(b"\xff\xd8\xff\xe0preview" + bytes([65 + n]) + b"\xff\xd9", "jpeg")
        previews.append(preview)
        ident = stage(web, key, SOURCES[n], preview=preview)
        provider.reply("已收下这一组资料。")
        threads.append(ask(web, "记录参考样式。", key=key, attachments=[dict(image_id=ident)])["thread_id"])
    for n in range(7):
        provider.reply("已记录。")
        ask(web, f"保留备注 {n}", thread_id=threads[0])
        assert not any(url in str(provider.requests[-1]) for url in previews)
    for i, thread in enumerate(threads):
        provider.reply(fn("read_conversation", section="images", number=1))
        provider.reply("已参考这次对话的缩略图。")
        result = ask(web, "照最开始的视觉风格继续。", thread_id=thread)
        assert previews[i] not in str(provider.requests[-2])
        request = provider.requests[-1]["messages"]
        assert previews[i] in str(request) and previews[1-i] not in str(request)
        assert all(original not in str(request) for original in SOURCES)
        assert "第 1 轮的历史缩略图" in str(request)
        assert "base64," not in str(result) and not result["attachments"]
    provider.reply("没有历史。")
    ask(web, "独立任务")
    methods = next(t["function"] for t in provider.requests[-1]["tools"]
                   if t["function"]["name"] == "read_conversation")
    assert "images" not in methods["parameters"]["properties"]["section"]["enum"]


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
    turn.window.summarizer=summarize
    records=[dict(tool="list_orders",round=i,id="row"+str(i),args={"offset":i},
                  resolved={"customer_id":"NEVER_FORWARD"},
                  result={"success":True,"data":{"text":"备料"*2000+str(i)+"结尾限制"}})
             for i in range(30)]
    records[-1]["result"]={"success":False,"error":"校验失败","location":{"cell":"B16"},"repair_ref":"x7"}
    async def check():
        before=await agent_flow.budgeted_prompt(turn, records, [], False)
        marker=turn.window.through
        assert marker and samples and turn.kernel_ctx.compacted
        for messages in (before,await agent_flow.budgeted_prompt(turn, records, [], False)):
            assert budget.cost(messages)<65536
            assert "B16" in str(messages) and "x7" in str(messages) and "结尾限制" in str(messages)
            assert "NEVER_FORWARD" not in str(messages)
        assert len(samples)==1 and turn.window.through==marker
        assert len(records[0]["result"]["data"]["text"])>4000
    asyncio.run(check())


@pytest.mark.parametrize("tool",["web_search","web_fetch","read_file","read_conversation","run_skill_script"])
def test_fallback_compaction_never_elevates_attachments_web_or_script_output(web, provider, tool):
    turn = prepare(web,"按现有资料核对。")
    marker = "非受信任内容-不应进入系统提示"
    rec = {"id":"q1", "tool":tool, "round":1, "args":{},
           "result":{"success":True, "tool":tool, "data":{"text": marker}}}
    for messages in (agent_flow.messages(turn,[rec],plain=True), agent_flow.final_messages(turn,[rec])):
        assert marker not in messages[0]["content"]
        assert any(m["role"]=="user" and marker in str(m["content"]) for m in messages)


def test_compacted_long_receipt_remains_openable_after_the_next_batch(web, provider, monkeypatch):
    from backend import conversation_memory
    turn = prepare(web,"保留所有单位与最后的更正。")
    monkeypatch.setattr(agent_flow, "MAX_CONTEXT", 65536)
    turn.window.summarizer = None
    records=[]
    async def check():
        for i in range(2):
            for j in range(4):
                index = i*4+j
                text = "明细"*23800 + ("排除历史过期报价" if index==1 else f"保留单价{index}")
                records.append({"tool":"read_file","id":str(index),"round":index,"args":{"attachment":index+1},
                                "result":{"tool":"read_file","success":True,"data":{"text":text}}})
            prompt=await agent_flow.budgeted_prompt(turn, records, [], False)
            assert budget.cost(prompt) < 65536
            assert "可回读的原始回执" in str(prompt)
            assert "明细" not in prompt[0]["content"]
        assert turn.window.through >= 4
    asyncio.run(check())
    page=conversation_memory.excerpt(turn,dict(section="receipt", number=2,query="历史过期报价"),records)
    assert "排除历史过期报价" in page["text"]
    # The model must be able to consume the exact requested excerpt, not a
    # second pointer back to the same oversized source.
    piece=conversation_memory.excerpt(turn,dict(section="receipt", number=2),records)
    assert not agent_flow.context_records(turn,[dict(id="page",tool="read_conversation",args={},
        result=dict(success=True,data=piece))])[0]["result"]["data"].get("context_compressed")


def test_projection_keeps_metadata_and_ends_of_separate_large_fields():
    data = {"page":3, "next_offset":24000, "text":"首段" + "引文\n" * 5000 + "更正一",
            "markdown":"正文" + "资料" * 5000 + "更正二", "rows":[["记录"]] * 5000}
    sample = budget.data_excerpt(data, 1200)
    assert len(sample.encode()) <= 1200
    for text in ('"next_offset":24000', '"page":3', '首段', '正文', '更正一', '更正二'):
        assert text in sample


def test_web_pages_trigger_one_metered_summary_without_duplicate_fetches(web, provider, monkeypatch):
    from backend import chat_model, web_tools

    summaries = []
    fetched = []

    def fetch(url, max_chars):
        fetched.append(url)
        return dict(url=url, title="资料", source="web_fetch", truncated=False,
                    text="甲" * 48000, markdown="乙" * 48000 + "本页末尾更正")

    async def observe(p, model, messages, tools=None, streaming=True):
        if messages[0]["content"].startswith("只把给定"):
            assert [m["role"] for m in messages] == ["system", "user"]
            assert not tools and not streaming
            assert budget.cost(messages) < 128 * 1024
            assert "tool_call_id" not in str(messages) and "tool_calls" not in str(messages)
            summaries.append(messages)
            yield "text", "前三份资料的可验证结论。"
            return
        async for event in provider.stream(p, model, messages, tools, streaming=streaming):
            yield event

    monkeypatch.setattr(chat_model, "stream", observe)
    monkeypatch.setattr(web_tools, "fetch", fetch)
    for i in range(4):
        provider.reply(fn("web_fetch", url=f"https://example.org/{i}", max_chars=50000))
    provider.reply("四份资料已核对。")
    result = ask(web, "请合并四份资料，保留最后更正。")
    assert len(summaries) == 1
    assert len(provider.requests) == 5 and len(result["sources"]) == 4
    assert len(set(fetched)) == len(fetched) == 4
    latest = provider.requests[-1]
    assert "前三份资料的可验证结论" in str(latest["messages"])
    assert latest["messages"][-1] == dict(role="user", content="请合并四份资料，保留最后更正。")
    assert "本页末尾更正" in str(latest["messages"][-2])
    assert "本页末尾更正" not in str(latest["messages"][0])
    assert all(budget.cost(req["messages"], req.get("tools")) < agent_flow.MAX_CONTEXT
               for req in provider.requests)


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
