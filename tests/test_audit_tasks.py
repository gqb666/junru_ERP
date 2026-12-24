"""Local-only acceptance tasks from the agent audit. No store, model or network access."""
from io import BytesIO

import pytest
from openpyxl import load_workbook
from backend import programs, web_tools
from test_agent import ask, fn, provider
from test_agent_space import AGENT, save
from test_agent_tasks import local_worker
from test_chat_uploads import upload
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3


def downloaded(web, reply):
    source, = [item for item in reply["sources"] if item.get("file_kind") == "xlsx"]
    return web.c.get("/api/work/files/" + source["file_id"]).raise_for_status().content


@pytest.mark.parametrize("as_shop", [False, True])
def test_batch_of_thirty_csv_then_reuse_saved_rows(web, provider, platform, monkeypatch, as_shop):
    allow3(web)
    send = shop if as_shop else ask
    agent = save(web, AGENT | dict(channel="agent1688" if as_shop else "chat"))
    calls = local_worker(monkeypatch, programs.RUNTIME)
    files = [upload(web, f"来源{n+1}.csv", f"region,count\n{n%3},{n+1}\n") for n in range(30)]
    code = """import csv
from collections import Counter
sums = Counter()
for doc in documents:
    rows = csv.DictReader(doc['content'].decode('utf-8-sig').splitlines())
    for row in rows:
        sums[row['region']] += int(row['count'])
emit_workbook('地区.xlsx',[dict(title='地区统计',columns=['地区','数量'],rows=sorted(sums.items()))])"""
    provider.reply(fn("execute_script", attachments=list(range(1,31)), code=code))
    provider.reply("已按三个地区汇总。")
    result = send(web, "清洗合并三十份 CSV 后分地区汇总。", file_ids=files, profile=agent["id"])
    assert len(calls) == 1 and len(calls[0]["data"]["documents"]) == 30
    assert not any(key in str(provider.requests) for key in files)
    original = downloaded(web, result)
    book = load_workbook(BytesIO(original), data_only=True)
    assert list(book.active.values)[3:] == [("0",145), ("1",155), ("2",165)]
    book.close()

    second = """ids={'0':'007','1':'031','2':'052'}
rows=[r+[ids[r[0]]] for r in data[0]['rows']]
emit_workbook('地区补列.xlsx',[dict(title='地区统计',columns=['地区','数量','商家编号'],rows=rows)])"""
    provider.reply(fn("execute_script", source="previous", version=1, code=second))
    provider.reply("沿用上次汇总，已按提供的顺序加列。")
    reply = send(web, "按上次地区顺序补上商家编号 007、031、052。",
                 thread_id=result["thread_id"], profile=agent["id"])
    assert len(calls) == 2 and not calls[1]["data"]["documents"] and not platform.calls
    book = load_workbook(BytesIO(downloaded(web, reply)), data_only=True)
    assert list(book.active.values)[3:] == [("0",145,"007"),("1",155,"031"),("2",165,"052")]
    book.close()
    assert downloaded(web, result) == original


def test_document_can_answer_after_search_unavailable(web, provider, monkeypatch):
    ids = [upload(web, "安装.md", "联调两天。"), upload(web, "报价.txt", "不含运输费。")]
    monkeypatch.setattr(web_tools, "_provider", lambda *a, **kw: None)

    def offline(*args, **kwargs):
        raise OSError("synthetic outage")

    monkeypatch.setattr(web_tools, "_request", offline)
    provider.reply(fn("web_search", query="服务标准"))
    provider.reply(fn("read_file", attachment=2), fn("read_file", attachment=1))
    provider.reply("据两份附件，报价不含运输费，联调两天。公开资料暂时无法核实。")
    result = ask(web, "如查不到公开资料，按报价、安装的顺序用文字列出表格旁的备注。", file_ids=ids)
    failed, quote, install = provider.facts()
    assert not failed["success"] and failed["error_code"] == "WEB_UNAVAILABLE"
    assert quote["data"]["text"] == "不含运输费。" and install["data"]["text"] == "联调两天。"
    assert result["delivery"]["files"] == 0
    assert all(not s.get("url") for s in result["sources"])


@pytest.mark.parametrize("repair", ("39.25", "null"))
def test_local_correction_has_no_dependency_on_sheet_name_address_or_language(web, provider, repair):
    pages = [dict(name="Materials", cells=[["Ref","Unit","Cost"],["#01","m","pending"]],
                  styles=[dict(range="C2",format="money")])]
    provider.reply(fn("create_workbook", title="Quote", worksheets=pages))
    provider.reply(fn("create_workbook", repair={"ref":"jr_1_0", "edits":[
        dict(path="/worksheets/0/cells/1/2",value_json=repair)]}))
    provider.reply("Quote is ready.")
    result = ask(web, "Prepare the quote. " + ("Use 39.25." if repair!="null" else "Cost unknown."))
    first = provider.facts()[0]
    assert first["location"]["cell"] == "C2" and first["location"]["sheet"] == "Materials"
    book = load_workbook(BytesIO(downloaded(web, result)))
    assert book.active["C2"].value == (39.25 if repair!="null" else None)
    assert book.active["C2"].number_format == "#,##0.00"
    book.close()
