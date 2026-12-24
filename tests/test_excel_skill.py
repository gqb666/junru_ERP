"""Excel guide, standalone grid generation, member scopes and download checks."""
from io import BytesIO
import json
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from jsonschema import Draft202012Validator

from agent.toolkit import check,TOOLS
from backend import chat_templates,cloud,excel_skill,sheet_grid,shop_agent
from backend.core import Rule
from cloud import workbook_review
from sheet_examples import forms,inventory,quotation,QUOTE,QUESTION
from test_agent import ask,fn,provider
from test_agent_space import save,AGENT,SKILL
from test_commerce import platform
from test_merchant import sample_book
from test_shop_agent import shop
from test_skill_grants import grant
from test_store_analytics import allow3
from test_workbook_layout import photos

STYLES=[
    dict(widths=[128,156,108,136,148,104,116],row_heights=[56,40,38,39,39,39,42,58],
         header_fill="#DDEBF7",title_fill="#173B60",header_row=2,grid="full"),
    dict(widths=[134,230],row_heights=[47,52,52,52],header_row=1,spans=["A2:A3"],header_fill="#FFFFFF",grid="full")
]


def read(raw):
    with ZipFile(BytesIO(raw)) as archive:
        assert archive.testzip() is None
        assert not any("externalLink" in k or k.endswith(".bin") for k in archive.namelist())
    book=load_workbook(BytesIO(raw))
    assert book.sheetnames==["到货验收单","库位卡"]
    sheet=book.active
    assert sheet.max_column==7 and sheet.max_row==8 and not sheet.auto_filter.ref
    assert sheet["A1"].font.color.rgb.endswith("FFFFFF")
    assert sheet["C3"].fill.fgColor.rgb.endswith("EDF4FC")
    assert sheet["A4"].data_type=="s" and sheet["A4"].value=="0017"
    assert {"A1:G1","A2:A3","B2:B3","C2:E2","F2:G2","A7:B7","A8:B8","C8:G8"}==set(str(m) for m in sheet.merged_cells.ranges)
    assert "C5*D5" in sheet["E5"].value and "SUM(E4:E6)" in sheet["E7"].value
    assert "F7/C7" in sheet["G7"].value and sheet["G7"].number_format=="0.00%"
    assert sheet.row_dimensions[8].height>sheet.row_dimensions[4].height
    assert len([c for row in sheet for c in row if c.data_type=="f"])==10
    card=book["库位卡"]
    assert str(card.merged_cells)=="A2:A3" and card.max_column==2 and card.max_row==4
    assert card["B3"].value=="A-02" and card["A1"].fill.fgColor.rgb.endswith("FFFFFF")
    assert card.column_dimensions["B"].width>card.column_dimensions["A"].width
    values=load_workbook(BytesIO(raw),data_only=True).active
    assert [values[f"E{i}"].value for i in (4,5,6,7)]==[100,109.5,0,209.5]
    assert values["G4"].value==.75 and values["G6"].value is None
    assert values["G7"].value==pytest.approx(12/14)


@pytest.mark.parametrize("channel,actor,manual,custom",[
    ("agent1688","P01",True,False),("agent1688","B01",False,False),
    ("chat","U0",False,False),("chat","U0",True,False),
    ("agent1688","U0",False,True),("chat","U0",False,True)])
def test_real_schema_and_workbook_in_all_chats(web,provider,platform,channel,actor,manual,custom):
    allow3(web)
    web.use(actor)
    send=shop if channel=="agent1688" else ask
    profile=save(web,AGENT|dict(channel=channel))["id"] if custom else ""
    provider.reply(fn("create_workbook",**forms()))
    provider.reply("两张表已生成。")
    result=send(web,QUESTION,**photos(web,channel,STYLES),profile=profile,skill="guide:xlsx" if manual else "")
    assert result["type"]=="done",result
    assert result["skill"]=="Excel 工作簿"
    req=provider.requests[0]
    assert excel_skill.method()["content"].strip() in req["messages"][0]["content"]
    names=provider.tools(0)
    assert "create_workbook" in names
    if channel=="agent1688":
        assert "shop_1688_ad_matrix" in names and not {"list_orders","run_python","read_accio_tool"}&names
        assert "dataset" not in next(t["function"]["parameters"]["properties"] for t in req["tools"] if t["function"]["name"]=="create_workbook")
    elif manual:assert "list_orders" in names and "run_python" not in names
    output=provider.facts()[-1]["data"]
    assert "10 个公式" in output["layout"] and "1 个合并区域" in output["layout"]
    link=result["sources"][0]["file_id"]
    assert link not in str(provider.requests)
    read(web.c.get("/api/work/files/"+link).raise_for_status().content)
    if profile:return
    step=next(s for s in result["steps"] if s.get("tool")=="create_workbook")
    inspect=web.post("chat/"+("1688/" if channel=="agent1688" else "")+"step",dict(turn=step["inspect"],step=step["id"]))
    assert "input_sheets" in str(inspect) and "0017" not in str(inspect)
    web.use("S01")
    assert web.c.get("/api/work/files/"+link).status_code==404


def test_skill_recall_both_access_checks_and_no_photo_in_regular_questions(web,provider,platform):
    allow3(web)
    web.use("P01")
    rows=web.c.get("/api/chat/1688/skills").json()["items"]
    book=next(r for r in rows if r["id"]=="xlsx")
    assert set(book["tools"])=={"create_workbook","draw_chart"}
    provider.reply(fn("load_skill",id="xlsx"))
    provider.reply("可制作工作簿。")
    shop(web,"可以做什么",skill="guide:xlsx")
    assert provider.facts()[-1]["data"]["guide"]==excel_skill.method()["content"].strip()
    provider.reply("你好。")
    shop(web,"你好")
    req=provider.requests[-1]
    f=next(t["function"] for t in req["tools"] if t["function"]["name"]=="create_workbook")
    assert {"layout","worksheets"}<=f["parameters"]["properties"].keys()
    assert not ({"dataset","month","store"} & f["parameters"]["properties"].keys())
    assert "连续目标" not in req["messages"][0]["content"]
    web.launch()
    grant(web,users={"P01":{"files":False}})
    web.use("P01")
    shop(web,"按图制表",skill="guide:xlsx",status=403)
    assert "xlsx" not in [r["id"] for r in web.c.get("/api/chat/1688/skills").json()["items"]]
    provider.reply("没有权限制作 Excel。")
    shop(web,"制作 Excel")
    assert "create_workbook" not in provider.tools(-1)


def test_shop_native_checker_is_only_for_an_attached_workbook(web,provider,platform,monkeypatch,tmp_path):
    allow3(web)
    calls=[]
    def checker(job):
        assert job["entry"]=="workbook" and "file_id" not in job
        calls.append(job["entry"])
        lint=lambda *args:json.dumps(dict(status="success",summary=dict(errors=0,warnings=0,infos=0),issues=[]))
        return dict(ok=True,engine="accio-cli",network=False,entry="workbook",**workbook_review.review(job,tmp_path,lint))
    monkeypatch.setattr(cloud,"request",checker)
    raw=sample_book()
    fid=web.c.post("/api/work/upload",files={"file":("输入.xlsx",raw)}).json()["file_id"]
    provider.reply(fn("accio_workbook_check"))
    provider.reply("核对完成。")
    result=shop(web,"请检查 Excel 的错引",file_id=fid)
    assert result["type"]=="done" and calls==["workbook"]
    assert web.c.get("/api/work/files/"+fid).content==raw
    assert fid not in str(provider.requests) and "2 项错误" in provider.facts()[0]["data"]["summary"]
    info=result["sources"][0]
    report=load_workbook(BytesIO(web.c.get("/api/work/files/"+info["file_id"]).content))
    assert report.sheetnames==["检查摘要","检查明细"]
    provider.reply("本轮没有附工作簿。")
    shop(web,"再检查一次",thread_id=result["thread_id"])
    assert "accio_workbook_check" not in provider.tools() and calls==["workbook"]


def test_mixed_photo_does_not_shift_later_image_or_merge_content():
    hints=[{},STYLES[1]]
    req=chat_templates.from_photos("按第二张图片制表",hints)
    card=forms()["worksheets"][1]
    payload=req.apply({"worksheets":[card]})
    assert payload["worksheets"][0]["merges"]==["A2:A3"]
    card["cells"][2][0]="另一库区"
    assert not req.apply({"worksheets":[card]})["worksheets"][0].get("merges")
    card["image"]=1
    assert "widths" not in req.apply({"worksheets":[card]})["worksheets"][0]
    card["image"]=3
    with pytest.raises(Rule):req.apply({"worksheets":[card]})


@pytest.mark.parametrize("text",["帮我复刻一下","照着这张做一份","给我转成表格","按原图还原"])
def test_detect_form_recreation_without_the_word_excel(text):
    assert chat_templates.from_photos(text,STYLES).styles==tuple(STYLES)
    assert not chat_templates.from_photos("帮我复刻一下",[{}])
    assert not chat_templates.from_photos("概括图片内容",STYLES)
    assert not chat_templates.from_photos("导出普通明细",STYLES,selected=True)
    assert chat_templates.from_photos("照做",STYLES,selected=True).styles==tuple(STYLES)


@pytest.mark.parametrize("scope",["business","shop"])
def test_exclusive_grid_input_and_no_unchecked_fields(scope):
    catalog=shop_agent.CATALOG if scope=="shop" else TOOLS
    check("create_workbook",forms(),catalog=catalog)
    for extra in (dict(dataset="daily"),dict(store="untrusted"),dict(month="2026-12"),dict(layout={}),inventory()):
        with pytest.raises(ValueError):check("create_workbook",forms()|extra,catalog=catalog)
    for extra in (dict(macros=["bad"]),dict(styles=[{"range":"A1","format":"[external]"}]),
                  dict(merges=["A1:XFD1000000"]),dict(calculations=[dict(target="E4",op="exec",inputs=["A1"])])):
        with pytest.raises(ValueError):
            check("create_workbook",dict(worksheets=[forms()["worksheets"][0]|extra]),catalog=catalog)
    with pytest.raises(ValueError):check("draw_chart",forms(),catalog=catalog)
    for name,tool in catalog.items():
        assert all(isinstance(v,dict) for v in tool["inputSchema"]["properties"].values()),name
    Draft202012Validator.check_schema(catalog["create_workbook"]["inputSchema"])


@pytest.mark.parametrize("channel",["agent1688","chat"])
def test_personal_excel_copy_keeps_edits_and_grid_on_a_short_request(web,provider,platform,channel):
    allow3(web)
    body="按班组区分。\n"+excel_skill.method()["content"]
    item=save(web,SKILL|dict(name="仓管制表",channel=channel,content=body))
    provider.reply(fn("create_workbook",worksheets=[dict(name="复核",cells=[["库位","工号"],["A-01","007"]])]))
    provider.reply("已经按班组区分。")
    reply=(shop if channel=="agent1688" else ask)(web,"照做",skill=item["id"])
    assert reply["type"]=="done" and reply["skill"]=="仓管制表"
    req=provider.requests[0]
    system=req["messages"][0]["content"]
    assert "按班组区分" in system and system.count("连续目标按首行")==1
    tools={v["function"]["name"]:v["function"]["parameters"] for v in req["tools"]}
    assert "worksheets" in tools["create_workbook"]["properties"]


def calc(target,op,*inputs):
    return dict(target=target,op=op,inputs=list(inputs))


@pytest.mark.parametrize("channel,custom",[("chat",False),("agent1688",False),("chat",True),("agent1688",True)])
def test_free_text_without_upload_or_skill_uses_full_authorized_workbook_tool(web,provider,platform,channel,custom):
    allow3(web)
    assert not web.state()["model"].get("vision")
    profile=save(web,AGENT|dict(channel=channel))["id"] if custom else ""
    send=shop if channel=="agent1688" else ask
    assert not excel_skill.REQUEST.search(QUOTE)
    provider.reply(fn("create_workbook",**quotation()))
    provider.reply("样品小计 200 元。")
    reply=send(web,QUOTE,profile=profile)
    assert reply["type"]=="done" and not reply["attachments"] and not platform.calls
    first=provider.requests[0]
    assert first["messages"][-1]["content"]==QUOTE
    assert "逐张辨别" not in first["messages"][0]["content"]
    params=next(t["function"]["parameters"] for t in first["tools"] if t["function"]["name"]=="create_workbook")
    Draft202012Validator(params).validate(quotation())
    assert {"worksheets","layout"}<=params["properties"].keys()
    assert ("dataset" in params["properties"])==(channel=="chat")
    receipt=provider.facts()[-1]["data"]["layout"]
    assert "1 个公式" in receipt and "按图" not in receipt
    raw=web.c.get("/api/work/files/"+reply["sources"][0]["file_id"]).raise_for_status().content
    book=load_workbook(BytesIO(raw))
    assert book.sheetnames==["报价单"] and book.active["A3"].value=="001"
    assert "C3*D3" in book.active["E3"].value and str(book.active.merged_cells)=="A1:E1"
    assert load_workbook(BytesIO(raw),data_only=True).active["E3"].value==200
    provider.reply("调整数量后，小计会跟着更新。")
    answer=send(web,"现在只解释一下小计怎么算，不再生成文件。",profile=profile,thread_id=reply["thread_id"])
    assert answer["type"]=="done" and not answer["sources"]
    assert len(web.c.get("/api/work/files").json()["items"])==1


def test_free_text_layout_repair_does_not_depend_on_guide_keyword(web,provider):
    params=quotation()
    bad=dict(params["worksheets"][0],calculations=[calc("E3","unknown","C3","D3")])
    provider.reply(fn("create_workbook",worksheets=[bad]))
    provider.reply(fn("create_workbook",**params))
    provider.reply("已完成。")
    reply=ask(web,QUOTE)
    assert not provider.facts()[0]["success"] and "calculations" in provider.facts()[0]["error"]
    assert provider.facts()[1]["success"] and len(reply["sources"])==1
    assert len(web.c.get("/api/work/files").json()["items"])==1


def test_react_repair_rejects_duplicate_workbook_call_and_exposes_bad_cell(web,provider):
    bad=dict(title="数值修复",columns=["项目","金额"],rows=[["A","错误"]],
             layout={"sums":["金额"]})
    good=bad|{"rows":[["A",None]]}
    provider.reply(fn("create_workbook",**bad))
    provider.reply(fn("create_workbook",**bad))
    provider.reply(fn("create_workbook",**good))
    provider.reply("已生成。")
    result=ask(web,"生成一个数值表格")
    facts=provider.facts()
    assert result["type"]=="done" and len(result["sources"])==1
    assert "第1行「金额」列" in facts[0]["error"]
    assert facts[1]["error_code"]=="REPAIR_REQUIRED"
    assert "修改调用参数" in provider.requests[2]["messages"][0]["content"]


@pytest.mark.parametrize("options,reason",[
    (dict(merges=["A1:B1"]),"覆盖"),
    (dict(merges=["A3:B3","A3:A4"]),"重叠"),
    (dict(styles=[{"range":"A1:C9","bold":True}]),"超出"),
    (dict(calculations=[calc("A1","add","B1","B2")]),"已有内容"),
    (dict(calculations=[calc("A3","sum","A1:A3")]),"循环引用"),
    (dict(calculations=[calc("A3","sum","A4"),calc("A4","sum","A3")]),"循环引用"),
    (dict(calculations=[calc("A3","sum","A1:A2"),calc("A4","sum","A1:A3")]),"重复汇总"),
    (dict(calculations=[calc("A3","sum","A1:A2"),calc("B3","sum","A3"),calc("A4","add","B3","A1")]),"重复汇总"),
    (dict(calculations=[calc("B3","sum","B1:B2")],styles=[dict(range="B3",format="date")]),"计算结果"),
    (dict(calculations=[calc("A3","sum","A1:A2"),calc("B3","sum","A2:B2"),calc("A4","sum","A3:B3")]),"重复汇总"),
    (dict(calculations=[calc("A3:A4","multiply","A4","B4")]),"超出"),
    (dict(calculations=[calc("A3","divide","A1","[其他.xlsx]B1")]),"地址"),
])
def test_grid_rejects_destructive_and_inconsistent_layouts(options,reason):
    page=dict(name="分区合计",cells=[[10,20],[1,2],[],[]])|options
    with pytest.raises(Rule,match=reason) as err:sheet_grid.render([page])
    assert err.value.code=="WORKBOOK_LAYOUT"


def test_repair_double_count_in_chat_before_one_download(web,provider):
    page=dict(name="收货",cells=[[10,20],[1,2],[],[]])
    items=[calc("A3","sum","A1:A2"),calc("B3","sum","B1:B2")]
    for block in ("A1:B3","A3:B3"):
        provider.reply(fn("create_workbook",worksheets=[page|dict(calculations=[*items,calc("A4","sum",block)])]))
    provider.reply("已修正合计。")
    msg=ask(web,"生成收货 Excel")
    assert len(msg["sources"])==1 and len(web.c.get("/api/work/files").json()["items"])==1
    assert "重复汇总" in provider.facts()[0]["error"] and any(s.get("recovered") for s in msg["steps"])
    blob=web.c.get("/api/work/files/"+msg["sources"][0]["file_id"]).content
    assert load_workbook(BytesIO(blob),data_only=True).active["A4"].value==33


def test_grid_types_empty_input_zero_and_untrusted_image_text():
    photo=['=HYPERLINK("https://example.invalid","查看")',"https://example.invalid","#DIV/0!","+2","@SUM(A1)"]
    page=dict(name="入库",cells=[photo,["00123","2026-12-21","￥1,200.00","18.5%"],[2,6,0,None],[],[]],
        styles=[dict(range=addr,format=fmt) for addr,fmt in zip(["A2","B2","C2","D2"],["text","date","money","percent"])],
        calculations=[calc(col+"4",op,"A3:C3") for col,op in zip("ABCDE",["sum","average","min","max","count"])]
                     +[calc("A5","add","A3","B3"),calc("B5","subtract","A3","B3"),
                       calc("C5","multiply","A3","C3"),calc("D5","divide","A3","C3"),calc("E5","add","D3","A3")])
    raw,_=sheet_grid.render([page])
    typed=load_workbook(BytesIO(raw)).active
    assert [c.value for c in typed[1]]==photo and all(c.data_type=="s" and not c.hyperlink for c in typed[1])
    rows=list(load_workbook(BytesIO(raw),data_only=True).active.values)
    assert rows[1][0]=="00123" and str(rows[1][1]).startswith("2026-12-21")
    assert rows[1][2:4]==(1200,.185) and rows[3]==(8,pytest.approx(8/3),0,6,3)
    assert rows[4]==(8,-4,0,None,None)

