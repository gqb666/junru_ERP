"""Real workbook, actor scope, result feedback and tool availability across model rounds."""
from io import BytesIO

import pytest
from openpyxl import load_workbook

from backend import agent_flow, call_edits
from backend.core import Rule
from test_agent import ask, provider, fn
from test_commerce import platform
from test_store_analytics import allow3
from test_shop_agent import shop


def book():
    pages = []
    for index, rows in enumerate([33, 32, 32, 32, 32], start=1):
        cells = [["项目", "金额"]] + [[f"明细{i}", i] for i in range(1, rows)]
        pages.append(dict(name=f"第{index}页", cells=cells, styles=[dict(range=f"B2:B{rows}", format="money")]))
    pages[3]["cells"][15][1] = "未报价"
    return dict(title="五表复核", worksheets=pages)


@pytest.mark.parametrize("as_shop", [True, False])
def test_repair_one_cell_without_resending_the_report(web, provider, platform, as_shop):
    allow3(web)
    provider.reply(fn("create_workbook", **book()))
    provider.reply("文件未生成。")
    provider.reply(fn("create_workbook", repair=dict(
        ref="jr_1_0", edits=[dict(path="/worksheets/3/cells/15/1", value_json="15")])))
    provider.reply("已交付。")
    result = (shop if as_shop else ask)(web, "把五份报价放在一个工作簿，第四页对应原报价为15。")
    first = provider.facts(1)[0]
    assert first["repair_ref"] == "jr_1_0"
    assert first["location"] == dict(path="/worksheets/3/cells/15/1", actual="string",
                                     expected="number|null", sheet="第4页", cell="B16", area="B2:B32")
    assert "第4页!B16" in first["error"]
    assert "检查 layout" not in provider.requests[1]["messages"][0]["content"]
    assert "文件未生成" not in str([e for e in result["events"] if e["type"]=="delta"])
    assert result["delivery"] == {"status": "delivered", "files": 1}
    assert not platform.calls
    data = web.c.get("/api/work/files/" + result["sources"][0]["file_id"]).raise_for_status().content
    wb = load_workbook(BytesIO(data))
    assert len(wb.worksheets) == 5 and sum(ws.max_row for ws in wb) == 161
    assert wb.worksheets[3]["B16"].value == 15
    assert wb.worksheets[0]["A33"].value == "明细32"


def test_repeat_read_does_not_prevent_export(web, platform, provider):
    allow3(web)
    for _ in range(2):
        provider.reply(fn("list_1688_stores"))
    provider.reply(fn("create_workbook", title="核对", columns=["项目"], rows=[["样本"]]))
    provider.reply("已完成。")
    result = shop(web, "查看授权店铺，再制作测试表")
    assert provider.tools(2) == provider.tools(0)
    assert sum(s.get("tool") == "list_1688_stores" for s in result["steps"]) == 1
    assert result["delivery"]["files"] == 1


def test_fix_survives_an_interleaved_read_and_does_not_reissue_success(web, provider):
    bad = book()
    good = book()
    good["worksheets"][3]["cells"][15][1] = None
    provider.reply(fn("create_workbook", **bad))
    provider.reply(fn("cash_summary", month="2027-09"))
    provider.reply("稍后再试。")
    provider.reply(fn("create_workbook", **good))
    provider.reply(fn("create_workbook", **good))
    provider.reply("交付成功。")
    result = ask(web, "核对流水并制表，缺少报价的格子留空")
    assert [r["success"] for r in provider.facts()] == [False, True, True]
    assert result["delivery"]["files"] == 1
    assert len(web.c.get("/api/work/files").json()["items"]) == 1


def test_edit_cannot_target_a_different_turn_or_tool_or_successful_write():
    patch = dict(repair=dict(ref="ref", edits=[dict(path="/title", value_json='"x"')]))
    for rows in ([], [{"id":"ref","tool":"run_python"}],
                 [{"id":"ref","tool":"create_workbook","repairable":True,"result":{"success":True}}]):
        with pytest.raises(Rule):
            call_edits.expand("create_workbook", patch, rows)
    data = dict(error_code="WORKBOOK_LAYOUT", error="第4页!B16", success=False, repair_ref="ref")
    row = dict(tool="create_workbook", result=data, args={"cells":["长文本"*10000]}, resolved={})
    assert agent_flow.context_records(None, [row])[0]["result"] == data
