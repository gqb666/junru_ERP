"""Test what the employee can actually use, independent of the text stream."""
import pytest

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
    assert web.c.get("/api/work/files").json()["items"] == []
    assert "incomplete" in web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]


def test_only_verified_files_belong_in_the_shelf(web, provider, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from backend.core import Rule

    original = artifacts.read
    before = []

    def observe(user, key, meta_only=False):
        meta, data = original(user, key)
        if meta_only:
            return meta
        # An independent request has no publication context. The title must
        # stay private even if validation is blocked in the middle of a read.
        def other_request():
            assert key not in {r["id"] for r in artifacts.listing(user)}
            try:
                original(user, key)
            except Rule as error:
                assert error.status == 404
            else:
                raise AssertionError("An unpublished file was readable")

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(other_request).result()
        before.append((key, artifacts.home(user)))
        return (meta, b"broken") if len(before) == 1 else (meta, data)

    monkeypatch.setattr(artifacts, "read", observe)
    for value in (1, 2):
        provider.reply(fn("create_workbook", title="同名报价表", columns=["价格"], rows=[[value]]))
    provider.reply("生成了第二版。")
    result = ask(web, "给我一份可下载的报价表")
    assert result["delivery"] == dict(status="delivered", files=1)
    (broken, folder), (kept, _) = before
    visible, = web.c.get("/api/work/files").json()["items"]
    assert kept == visible["id"] and broken != kept
    assert not list(folder.glob("*.pending"))
    assert not list(folder.glob(broken + ".*"))
    assert (folder / (kept + ".blob")).exists()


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


def test_details_cannot_borrow_column_or_row_counts_from_a_different_sheet(web, provider):
    from io import BytesIO
    from openpyxl import load_workbook

    goal = dict(title="客户明细", proof="file", file="xlsx", columns=["账号", "地区"],
                sheets=["客户"], min_rows=12)
    rows = [[f"采购{i+1}", ["华东","华南","华北"][i%3]] for i in range(12)]
    totals = [["地区", "人数"], ["华东", 4], ["华南", 4], ["华北", 4]]
    for body, done in (
        ([["账号"], *[[r[0]] for r in rows]], False),
        ([["十二月明细"], ["账号", "地区"], *rows[:11]], False),
        ([["十二月明细"], ["账号", "地区"], *rows], True),
    ):
        provider.reply(fn("task_plan", items=[goal]))
        provider.reply(fn("create_workbook", title="客户清单", worksheets=[
            dict(name="客户", cells=body), dict(name="地区合计", cells=totals)]))
        provider.reply("已生成。")
        if not done:
            provider.reply("需继续补充。")
        result = ask(web, "交付十二名客户的明细和三地合计。")
        assert result["plan"][0]["done"] is done
        assert result["delivery"]["status"] == ("delivered" if done else "partial")
    file = next(s["file_id"] for s in result["sources"] if s.get("file_id"))
    book = load_workbook(BytesIO(web.c.get("/api/work/files/"+file).content), read_only=True)
    try:
        assert [list(v) for v in book["客户"].values][2:] == rows
        assert [list(v) for v in book["地区合计"].values] == totals
    finally:
        book.close()


def test_only_a_verified_product_survives_a_partial_failure(web, provider, monkeypatch):
    original = artifacts.read
    def read(user, key, *args, **kw):
        result = original(user, key, *args, **kw)
        if isinstance(result, tuple) and result[0]["name"] == "地区表.xlsx":
            return result[0], b"!" * len(result[1])
        return result

    monkeypatch.setattr(artifacts, "read", read)
    for title in ["明细", "地区表"]:
        provider.reply(fn("create_workbook", title=title, columns=["区域"], rows=[["华东"]]))
    provider.reply("已保存第一份。")
    provider.reply("第二份需要补齐。")
    answer = ask(web,"分开交付两份报表。")
    assert answer["delivery"] == {"status": "partial", "files": 1}
    assert [row["title"] for row in answer["sources"] if row.get("file_id")] == ["明细.xlsx"]
    assert [f["name"] for f in web.c.get("/api/work/files").json()["items"]] == ["明细.xlsx"]
    assert tasks(web)[0]["status"] == "incomplete"


def test_successful_unrelated_workbook_cannot_erase_an_earlier_failure(web, provider, monkeypatch):
    original = artifacts.read

    def corrupt_one(user, key, *args, **kwargs):
        value = original(user, key, *args, **kwargs)
        if isinstance(value, tuple) and value[0]["name"] == "未读成功.xlsx":
            return value[0], b"!" * len(value[1])
        return value

    monkeypatch.setattr(artifacts, "read", corrupt_one)
    for title in ["未读成功", "独立成品"]:
        provider.reply(fn("create_workbook", title=title, columns=["区域"], rows=[["华东"]]))
    provider.reply("只有独立成品可以下载。")
    provider.reply("首份文件仍无法读取。")
    answer = ask(web, "生成两份材料。")
    assert answer["delivery"] == {"status": "partial", "files": 1}
    assert "未读成功" in answer["incomplete"]
    assert [s["title"] for s in answer["sources"]] == ["独立成品.xlsx"]
    assert [item["name"] for item in web.c.get("/api/work/files").json()["items"]] == ["独立成品.xlsx"]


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


def test_first_plan_requirements_cannot_be_erased_as_temporary(web, provider):
    from types import SimpleNamespace
    from backend import agent_runtime
    turn=SimpleNamespace(text="生成 Word 报告",allowed={"execute_script"},task=SimpleNamespace(items=[],version=0))
    agent_runtime.plan(turn,dict(items=[dict(title="Word 报告",proof="file",file="docx",temporary=True)]))
    agent_runtime.plan(turn,dict(items=[dict(title="中间计算",proof="tool",tool="execute_script",temporary=True)],replace_steps=True))
    assert any(item["title"]=="Word 报告" and not item.get("temporary") for item in turn.task.items)


@pytest.mark.parametrize(("text", "expected"), [
    ("请撰写一份world并导出", ("docx",)),
    ("生成PPT文件并给我下载", ("pptx",)),
    ("把结果导出为Excel工作簿", ("xlsx",)),
    ("写一份普通文字说明", ()),
])
def test_requested_file_formats_are_preserved_without_choosing_a_tool(text, expected):
    from backend.agent_tasks import requested_files
    assert requested_files(text) == expected
