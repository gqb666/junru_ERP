"""Test what the employee can actually use, independent of the text stream."""
from backend import artifacts
from test_agent import ask, fn, provider
from test_task_journal import tasks


def test_message_done_is_not_a_file_receipt(web, provider):
    provider.reply("我已生成文件。")
    result = ask(web, "把汇总导出给我")
    assert result["delivery"] == {"status": "answered", "files": 0}
    assert not result["sources"]
    assert tasks(web)[0]["label"] == "已答复"
    saved = web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]
    assert saved["delivery"] == result["delivery"]


def test_readback_failure_is_a_tool_result_and_never_a_download(web, provider, monkeypatch):
    real = artifacts.read

    def corrupt(user, key, *args, **kwargs):
        item = real(user, key, *args, **kwargs)
        if isinstance(item, tuple):
            return item[0], b"!" * len(item[1])
        return item

    monkeypatch.setattr(artifacts, "read", corrupt)
    provider.reply(fn("create_workbook", title="价格单", columns=["价格"], rows=[[15]]))
    provider.reply("无法交付这份文件。")
    provider.reply("文件不可读取。")
    result = ask(web, "制作工作簿")
    assert provider.facts(1)[-1]["error_code"] == "OUTPUT_INVALID"
    assert result["delivery"] == {"status": "incomplete", "files": 0}
    assert result["incomplete"] and not result["sources"] and not result.get("details")
    assert tasks(web)[0]["status"] == "incomplete"
    assert "incomplete" in web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]


def test_plan_distinguishes_table_and_empty_template(web, provider):
    goal = dict(title="交付明细", proof="file", file="xlsx", sheets=["客户"], columns=["账号", "地区"])
    for template in (False, True):
        provider.outputs.clear()
        provider.reply(fn("task_plan", items=[goal | ({"min_rows": 0} if template else {})]))
        provider.reply(fn("create_workbook", title="名单", worksheets=[dict(name="客户", cells=[["账号", "地区"]])]))
        provider.reply("已生成。")
        provider.reply("只有模板。")
        result = ask(web, "生成空白名单" if template else "整理客户明细")
        assert result["plan"][0]["done"] is template
        assert result["delivery"]["status"] == ("delivered" if template else "partial")
        assert tasks(web)[0]["progress"]["delivery"] == result["delivery"]


def test_replan_changes_means_and_keeps_explicit_goals(web, provider):
    goal = dict(title="实际回款", proof="query")
    temporary = dict(title="工作底稿", proof="file", temporary=True)
    provider.reply(fn("task_plan", items=[goal, temporary]))
    provider.reply(fn("task_plan", items=[goal], replace_steps=True))
    provider.reply(fn("cash_summary", month="2027-09"))
    provider.reply("已查到。")
    result = ask(web, "核查九月回款")
    assert len(result["plan"]) == 1 and result["plan"][0]["done"]
    assert result["delivery"]["status"] == "completed"
