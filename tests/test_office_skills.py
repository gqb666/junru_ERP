"""Real Office generation through chat, using synthetic model calls and test-only records."""
from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from backend import artifacts, excel, office_files, office_tools
from backend.core import Rule
from test_agent import ask, fn, post, provider
from test_agent_space import AGENT, save
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3
from test_skill_grants import grant

TABLE = dict(columns=["区域", "上周询盘", "本周询盘", "已跟进"], rows=[
    ["华东", 41, 54, 48], ["华南", 32, 37, 32], ["华北", 23, 29, 27]])
PRESENTATION = dict(title="区域经营周报", slides=[
    dict(layout="cover", title="华东贡献了过半新增询盘", body="区域经营周报    9 月 13 日至 19 日    模拟数据"),
    dict(title="本周新增 24 条询盘，华东贡献 13 条", body="三地询盘合计从 96 条增至 120 条，环比增长 25%。",
         chart=dict(kind="column", categories=["华东", "华南", "华北"],
                    series=[dict(name="上周", values=[41,32,23]), dict(name="本周", values=[54,37,29])]),
         notes="本页使用模拟数字。演示时请强调新增量与总量的区别。"),
    dict(title="华东还有 6 条询盘待跟进", body="本周合计跟进 107 条，仍有 13 条需要联系。", table=TABLE),
    dict(title="下周优先处理未跟进的 13 条询盘",
         points=["华东先联系 6 位尚未收到回复的买家。", "华南核对 5 条询盘的产品规格，再发报价。",
                 "华北补齐 2 条询盘的交付时间，周三复核进展。"])])
DOCUMENT = dict(title="区域经营周报", subtitle="9 月 13 日至 19 日    运营组    模拟数据", sections=[
    dict(heading="华东贡献了过半新增询盘", paragraphs=[
        "本周三地共收到 120 条询盘，较上周增加 24 条，增长 25%。其中华东新增 13 条，占全部增量的 54.2%。"]),
    dict(heading="各区域跟进情况", table=TABLE),
    dict(heading="下周安排", bullets=[
        "华东先联系 6 位尚未收到回复的买家。",
        "华南核对 5 条询盘的产品规格，再发报价。",
        "华北补齐 2 条询盘的交付时间，周三复核进展。"]),
    dict(heading="统计说明", level=2, paragraphs=[
        "本表按区域统计询盘条数。已跟进表示本周有过至少一次人工联系，不能直接视为成交。"])])
WORKBOOK = dict(title="区域经营周报", columns=["区域","上周询盘","本周询盘","已跟进","跟进率","投放金额","下一步"],
                rows=[["华东",41,54,48,48/54,3280.4,"优先联系未回复的 6 位买家"],
                      ["华南",32,37,32,32/37,2199.2,"确认产品规格并发报价"],
                      ["华北",23,29,27,27/29,1834.5,"补齐交付时间"],
                      ["合计",96,120,107,107/120,7314.1,"周三复核进展"]])


@pytest.mark.parametrize("mode", ["general", "custom", "shop"])
@pytest.mark.parametrize("key,content,ext", [("pptx-generator", PRESENTATION, "pptx"),
                                             ("minimax-docx", DOCUMENT, "docx")])
def test_office_sse_real_generation_and_reupload(web, provider, platform, mode, key, content, ext, tmp_path):
    allow3(web)
    extra = {"profile":save(web, AGENT)["id"]} if mode == "custom" else {}
    send = shop if mode == "shop" else ask
    action = office_tools.SKILLS[key]
    provider.reply(fn(action, **content))
    provider.reply("文件已保存。")
    result = send(web,"生成周报",skill="hub:" + key, **extra)
    assert set(office_tools.SKILLS.values()) <= provider.tools(0)
    fact = provider.facts()[0]
    assert fact["success"], fact
    ref = next(s for s in result["sources"] if s.get("file_kind") == ext)
    assert ref["tool"] == action
    assert result["delivery"]["status"] == "delivered" and result["delivery"]["files"] == 1
    url = "/api/work/files/" + ref["file_id"]
    response = web.c.get(url)
    assert response.status_code == 200 and response.headers["content-type"] == office_files.MIME[ext]
    data = response.content
    (tmp_path / ("sample." + ext)).write_bytes(data)
    preview = office_files.contents(data, ext, generated=True)
    assert "华东" in preview[0] and len(preview) == (1 if ext == "docx" else 4)
    with ZipFile(BytesIO(data)) as doc:
        if ext == "pptx":
            assert "ppt/charts/chart1.xml" in doc.namelist()
            assert any(name.endswith(".xlsx") for name in doc.namelist())
            assert b"<a:tbl>" in doc.read("ppt/slides/slide3.xml")
            assert "本页使用模拟数字" in doc.read("ppt/notesSlides/notesSlide2.xml").decode()
        else:
            xml = doc.read("word/document.xml").decode()
            assert "w:tblHeader" in xml and "Heading1" in xml and "Heading2" in xml
            assert "PAGE" in doc.read("word/footer1.xml").decode()
    uploaded = web.c.post("/api/work/upload", files={"file":("test." + ext, data)})
    assert uploaded.status_code == 200, uploaded.text[:160]
    provider.reply(fn("read_file", offset=0, length=1000))
    provider.reply("已回读。")
    send(web, "回读附件", file_ids=[uploaded.json()["file_id"]], **extra)
    assert "华东" in str(provider.facts()[0]["data"])
    assert not platform.calls
    web.use("S01")
    assert web.c.get(url).status_code == 404


def test_excel_minimax_selection_and_real_default_formats(web, provider, tmp_path):
    provider.reply(fn("create_workbook", **WORKBOOK))
    provider.reply("已生成工作簿。")
    result = ask(web, "制作周报", skill="hub:minimax-xlsx")
    assert provider.facts()[0]["success"]
    ref = next(s for s in result["sources"] if s.get("file_kind") == "xlsx")
    raw = web.c.get("/api/work/files/" + ref["file_id"]).content
    (tmp_path / "sample.xlsx").write_bytes(raw)
    sheet = load_workbook(BytesIO(raw)).active
    assert sheet.freeze_panes == "B4" and sheet.auto_filter.ref == "A3:G7"
    assert sheet["E4"].number_format == "0.00%" and sheet["F4"].number_format == excel.FORMATS["¥"]
    assert sheet["A7"].font.bold and sheet["E7"].fill.fgColor != sheet["E6"].fill.fgColor
    assert sheet["C4"].alignment.horizontal == "right"
    assert sheet.column_dimensions["G"].width > sheet.column_dimensions["B"].width
    assert sheet["B4"].value == 41 and sheet["E7"].value == pytest.approx(107/120)
    assert sheet.row_dimensions[1].height >= 35


def test_office_availability_follows_library_files_and_switch(web, provider):
    keys = set(office_tools.SKILLS)
    def available():
        return {item["id"] for item in web.c.get("/api/work/skill-center").json()["items"]
                if item.get("office") and item["status"]=="ready"}
    assert available() == keys
    web.post("work/skill-hub-state",{"id":"minimax-docx","enabled":False})
    assert available() == keys - {"minimax-docx"}
    post(web,"Word",status=403,skill="hub:minimax-docx")
    web.use("S01")
    provider.reply("已核对。")
    ask(web, "列出工具")
    assert "create_document" not in provider.tools() and "create_presentation" in provider.tools()
    web.launch()
    grant(web, users={"S01": {"files":False}})
    web.use("S01")
    assert not available() and not web.state()["office_skills"]
    provider.reply("已核对。")
    ask(web, "列出工具")
    assert not provider.tools() & set(office_tools.SKILLS.values())


def test_invalid_presentation_can_be_corrected_before_delivery(web, provider):
    bad = dict(title=PRESENTATION["title"],slides=[dict(title="示例",table=dict(columns=["地区","数据"],rows=[["华东"]]))])
    provider.reply(fn("create_presentation", **bad))
    provider.reply(fn("create_presentation", **PRESENTATION))
    provider.reply("更正完成。")
    reply = ask(web, "制作幻灯片")
    assert [f["success"] for f in provider.facts()] == [False, True]
    assert len([s for s in reply["sources"] if s.get("file_id")]) == 1
    assert "第 1 页" in str(provider.facts()[0])
    assert provider.facts()[0]["repair_ref"] and any(step.get("recovered") for step in reply["steps"])


@pytest.mark.parametrize("kind", ["docx","pptx"])
def test_bad_archive_not_a_document(kind):
    with pytest.raises(Rule):
        artifacts.plain("fake."+kind, b"file")
