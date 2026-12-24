"""Verify new versions against the source bytes, formulas, styles and data."""
from io import BytesIO

import pytest
from openpyxl import load_workbook

from backend import programs
from sheet_examples import quotation, revised_quotation
from test_agent import ask, fn, provider
from test_agent_tasks import local_worker
from test_audit_tasks import downloaded
from test_commerce import platform
from test_personal_workspace import add
from test_shop_agent import shop
from test_store_analytics import allow3


def column(title, values, header=2):
    return dict(sheet=1, header_row=header, header=title, values=values)


@pytest.mark.parametrize("merchant", [False, True])
def test_add_to_an_older_version_preserves_calculations_and_rechecks_output(web, provider, platform, merchant):
    allow3(web)
    send = shop if merchant else ask
    thread = ""
    prior = []
    for spec in (quotation(), revised_quotation()):
        provider.reply(fn("create_workbook", **spec))
        provider.reply("已保存。")
        response = send(web, "生成报价单", thread_id=thread)
        thread = response["thread_id"]
        prior.append((response, downloaded(web, response)))
    assert "extend_workbook" not in provider.tools(0)
    provider.reply(fn("read_saved_table", version=2))
    provider.reply(fn("extend_workbook", version=2, title="旧版加列",
                      columns=[column("经销商", ["000080"]), column("备注", ["=3+4"])]))
    provider.reply("第一版的数量、报价、公式未变，加列后单独保存。")
    out = send(web, "第一版补经销商编号和备注，保留原公式", thread_id=thread)
    assert "extend_workbook" in provider.tools()
    assert out["delivery"] == dict(status="delivered", files=1)
    assert not platform.calls
    assert all(downloaded(web, item) == raw for item, raw in prior)
    assert all(item["sources"][0]["file_id"] not in str(provider.requests) for item, _ in prior)
    old = load_workbook(BytesIO(prior[0][1]))
    new = downloaded(web, out)
    live = load_workbook(BytesIO(new))
    cached = load_workbook(BytesIO(new), data_only=True)
    try:
        sheet = live.active
        assert live.sheetnames == old.sheetnames and set(sheet.merged_cells) == set(old.active.merged_cells)
        for row in old.active:
            for original in row:
                cell = sheet[original.coordinate]
                assert (cell.value, cell.number_format) == (original.value, original.number_format)
                assert cell.fill.fgColor.rgb == original.fill.fgColor.rgb
        assert sheet["E3"].data_type == "f" and cached.active["E3"].value == 200
        assert sheet["F3"].value == "000080" and sheet["G3"].data_type == "s"
        assert sheet["G3"].value == "=3+4" and sheet.max_row == 3
    finally:
        for book in (old, live, cached):
            book.close()
    provider.reply(fn("read_saved_table", version=1))
    provider.reply("已回读新版。")
    send(web, "核对新列", thread_id=thread)
    last = provider.facts()[-1]["data"]
    assert last["versions"] == 3 and last["rows"][-1][-2:] == ["000080", "=3+4"]


def test_versions_include_two_files_in_one_script_and_preserve_original_filter(web, provider, monkeypatch):
    local_worker(monkeypatch, programs.RUNTIME)
    script = """for n in (1,2):
    emit_workbook(str(n)+'.xlsx',[dict(title='统计',columns=['组别','数量'],rows=[['水箱',n]])])"""
    provider.reply(fn("execute_script", code=script))
    provider.reply("两份资料已备齐。")
    result = ask(web, "分两份给我")
    assert result["delivery"]["files"] == 2
    provider.reply(fn("extend_workbook", version=2, columns=[dict(header="地区",values=["北京"])]))
    provider.reply("已补地区。")
    out = ask(web, "第一份加地区", thread_id=result["thread_id"])
    book = load_workbook(BytesIO(downloaded(web, out)), data_only=True)
    try:
        assert tuple(book.active.values)[3] == ("水箱", 1, "北京")
        assert book.active.auto_filter.ref == "A3:C4"
        assert book.active["C3"].value == "地区"
    finally:
        book.close()


def test_no_foreign_folder_or_unrelated_thread_workbook(web, provider):
    folder = add(web,"独立文件夹")["id"]
    provider.reply(fn("create_workbook", **quotation()))
    provider.reply("已生成。")
    out = ask(web, "请先制表", folder=folder)
    provider.reply("没有可以修改的表格。")
    ask(web, "另一段对话")
    assert "extend_workbook" not in provider.tools()
    provider.reply("另一个工作目录没有上一份报价。")
    ask(web, "请查看", thread_id=out["thread_id"], folder="")
    assert "extend_workbook" not in provider.tools() and "read_saved_table" not in provider.tools()
    assert "样品报价单" not in str(provider.requests[-1])
    assert len(web.c.get("/api/work/files").json()["items"]) == 1
