"""Only the chart's actual exported row can be opened, including on old workbooks."""
from backend import excel
from test_agent import ask, fn, provider

COLUMNS = ["地区", "询盘人数", "渠道", "负责人"]
ROWS = [["华东", 8, "线下", "甲"], ["华北", None, "门店", "乙"], ["华东", 8, "线上", "丙"]]


def test_chart_points_reference_the_file_not_the_first_matching_label(web, provider):
    provider.reply(fn("draw_chart", title="月度对比", columns=COLUMNS, rows=ROWS, kind="bar"))
    provider.reply("图表已生成。")
    response = ask(web, "展示询盘情况。")
    file = next(s["file_id"] for s in response["sources"] if s.get("file_id"))
    url = f"/api/work/files/{file}/chart"
    preview = web.c.get(url).raise_for_status().json()
    assert list(preview) == ["chart"] and "丙" not in str(preview)
    assert [p["source_row"] for p in preview["chart"]["points"]] == [4, 6]
    point = web.c.get(url, params={"point": 1}).raise_for_status().json()
    assert point["sheet"] == "月度对比" and point["row"] == 6
    assert [x["label"] for x in point["fields"]] == COLUMNS
    assert [x["value"] for x in point["fields"]] == ROWS[-1]
    for other in (-1, 2):
        assert web.c.get(url, params={"point": other}).status_code == 422
    web.use("S02")
    assert web.c.get(url).status_code == 404
    assert web.c.get(url, params={"point": 0}).status_code == 404
    web.launch()
    web.post("work/remove", {"id": file})
    assert web.c.get(url, params={"point": 1}).status_code == 404


def test_legacy_charts_skip_blanks_by_original_order():
    table = excel.custom(COLUMNS, ROWS, "历史图表")
    chart = excel.chart_data(table)
    for p in chart["points"]:
        del p["source_row"]
    data = excel.workbook([table], "2027-09", chart=chart)
    assert excel.chart_row(data, chart, 1)["row"] == 6
