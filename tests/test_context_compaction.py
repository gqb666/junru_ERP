import asyncio
from backend.context_compaction import compact,compact_with_model


def test_structured_history_keeps_recent_turns_and_bounds_prompt_copy():
    rows=[]
    for index in range(30):
        rows.extend([{"role":"user","content":"问题 "+str(index)+" "*500},
                     {"role":"assistant","content":"回答 "+str(index)+" "*900}])
    result=compact(rows,max_bytes=12000)
    assert len(result)<len(rows)
    assert result[-1]["content"].startswith("回答 29")
    assert result[0]["role"]=="system"


def test_compaction_preserves_visible_references_and_incomplete_state():
    rows=[]
    for index in range(12):
        rows.extend([{"role":"user","content":"核对文件 报表.xlsx"},
                     {"role":"assistant","content":"【客户1】已核实，仍有未返回数据。"}])
    summary=compact(rows,max_bytes=1000)[0]["content"]
    assert "报表.xlsx" in summary and "【客户1】" in summary and "incomplete_turns" in summary


def test_semantic_compaction_falls_back_when_summarizer_fails():
    rows=[{"role":"user","content":"目标"},{"role":"assistant","content":"未完成"}]*20
    async def bad(_):raise TimeoutError()
    result=asyncio.run(compact_with_model(rows,summarizer=bad,max_bytes=600))
    assert result[0]["role"]=="system" and len(str(result))<len(str(rows))
