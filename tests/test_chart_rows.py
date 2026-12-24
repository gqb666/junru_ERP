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


def test_chart_error_is_local_and_correctable_after_an_independent_read(web, provider):
    provider.reply(fn("draw_chart", columns=["季度","金额"], rows=[["一",5],["二","待复核"]],
                      title="季度对照", x="季度", y="金额"))
    provider.reply(fn("cash_summary", month="2027-09"))
    provider.reply(fn("draw_chart", repair={"ref":"jr_1_0","edits":[
        {"path":"/rows/1/1","value_json":"8"}]}))
    provider.reply("已修正。")
    out = ask(web, "两季分别是 5 和 8，画出对照图，另核对九月回款。")
    error, read, fixed = provider.facts()
    assert error["error_code"] == "CHART_DATA"
    assert error["location"] == {"path":"/rows/1/1", "actual":"string", "expected":"number|null"}
    assert error["repair_ref"] == "jr_1_0" and read["success"] and fixed["success"]
    assert out["delivery"] == {"status":"delivered", "files":1}
    source, = [s for s in out["sources"] if s.get("file_id")]
    data = web.c.get("/api/work/files/" + source["file_id"] + "/chart").raise_for_status().json()
    assert [p["value"] for p in data["chart"]["points"]] == [5,8]


def test_legacy_charts_skip_blanks_by_original_order():
    table = excel.custom(COLUMNS, ROWS, "历史图表")
    chart = excel.chart_data(table)
    for p in chart["points"]:
        del p["source_row"]
    data = excel.workbook([table], "2027-09", chart=chart)
    assert excel.chart_row(data, chart, 1)["row"] == 6
