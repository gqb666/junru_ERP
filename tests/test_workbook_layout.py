"""Exercise the downloaded XLSX, including follow-ups through the in-process MCP."""
from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest
from sqlalchemy import select

from agent.toolkit import check
from backend import db,excel,workbook_layout,chat_templates
from backend.core import Rule
from backend.models import uid,Provider
from test_agent import ask,fn,provider
from test_agent_space import AGENT,save
from test_chat_uploads import enable_vision,stage,photo,JPEG,SOURCES
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3

COLUMNS=["店铺",*workbook_layout.AD_COLUMNS]
STYLES=[
    {"widths":[45,88,50,40,58,44,68,68],"grid":"labels","title_fill":"#FCE4D6",
     "header_fill":"#FFFF00","total_fill":"#FFF2CC","total_label_only":True,"heights":[12,22,12]},
    {"header_fill":"#FFFF00","grid":"full","total_fill":"#FCE4D6"},
    {"header_fill":"#FFFF00","grid":"full","total_fill":"#FFF2CC"},
]
QUESTION="请你按照表格要求依次填写三个店铺，分别为：君如、智洁、君梦"
PERIOD="12.15-12.21"
TITLE="三店投放监测表"
ROWS=[
    ["君如",PERIOD,"SKA-个性化解决方案",20,5,999,1,99,2],
    ["君如",PERIOD,"SKA-跨境9.2",60,10,6,5,"50%",12],
    ["君如",PERIOD,"总计",1234,999,99,999,99,20],
    ["智洁",PERIOD,"关键词卡位（本期无投放记录）",None,None,None,None,None,None],
    ["智洁",None,"首位展示",19.75,2,10,0,0,None],
    ["智洁",None,"个性模式方案",25.25,7,None,3,None,None],
    ["君梦",PERIOD,"关键词卡位",48,20,2.4,3,.15,16],
    ["君梦",PERIOD,"找工厂解决方案",0,0,None,0,None,None],
]


def photos(web,channel,styles=STYLES):
    enable_vision()
    key=uid()
    ids=[stage(web,key,SOURCES[i],channel,sheet_style=style) for i,style in enumerate(styles)]
    return dict(key=key,attachments=[dict(image_id=v) for v in ids])


def inspect(raw,heading=TITLE):
    wb=load_workbook(BytesIO(raw))
    assert wb.sheetnames==["君如","智洁","君梦"]
    assert wb.active.title=="君如"
    for i,(ws,merged) in enumerate(zip(wb,({"A1:H1","A3:A5"},{"A2:A5"},{"A2:A4"}))):
        h=2 if i==0 else 1
        assert ws.max_column==8
        assert {str(m) for m in ws.merged_cells.ranges}==merged
        assert [c.value for c in ws[h]]==COLUMNS[1:]
        assert ws.auto_filter.ref is None and not ws.freeze_panes
        assert all(c.fill.fgColor.rgb.endswith("FFFF00") for c in ws[h])
        assert ws.cell(h+1,1).value==PERIOD
        assert ws.cell(h+1,1).alignment.vertical=="center"
        assert ws.cell(h+1,2).border.right.style=="thin"
        assert ws.cell(ws.max_row,2).fill.fgColor.rgb.endswith(STYLES[i]["total_fill"][1:])
        assert ws.cell(ws.max_row,2).value=="总计"
        assert "SUM(" in ws.cell(ws.max_row,3).value
        for r in range(h+1,ws.max_row+1):
            assert f"C{r}/D{r}" in ws[f"E{r}"].value
            assert f"F{r}/D{r}" in ws[f"G{r}"].value
            assert f"C{r}/F{r}" in ws[f"H{r}"].value
            assert ws[f"G{r}"].number_format=="0.00%" and ws[f"H{r}"].number_format=="0.00"
    first=wb.active
    assert first["A1"].value==heading and first["A1"].fill.fgColor.rgb.endswith("FCE4D6")
    assert first["C5"].fill.patternType is None and first["C4"].fill.patternType is None
    assert first.row_dimensions[4].height>first.row_dimensions[3].height
    assert first.column_dimensions["B"].width>first.column_dimensions["A"].width
    data=load_workbook(BytesIO(raw),data_only=True)
    assert tuple(data.active.values)[-1][2:]==pytest.approx((80,15,80/15,6,.4,80/6))
    assert data["智洁"]["B2"].value=="关键词卡位"
    assert tuple(data["智洁"].values)[1][2:]==(None,)*6
    assert tuple(data["智洁"].values)[2][2:]==(19.75,2,9.875,0,0,None)
    assert tuple(data["智洁"].values)[-1][2:]==pytest.approx((45,9,5,3,1/3,15))
    assert tuple(data["君梦"].values)[2][2:]==(0,0,None,0,None,None)
    assert tuple(data["君梦"].values)[-1][2:]==(48,20,2.4,3,.15,16)
    assert not any(c.data_type=="e" for ws in data for row in ws for c in row)


@pytest.mark.parametrize("channel,role,custom",[("agent1688","U0",False),("agent1688","P01",False),
    ("agent1688","B01",False),("agent1688","U0",True),("chat","U0",False),("chat","U0",True)])
def test_picture_then_followup_export(web,platform,provider,channel,role,custom):
    allow3(web)
    web.use(role)
    profile=save(web,AGENT|dict(channel=channel))["id"] if custom else ""
    send=shop if channel=="agent1688" else ask
    provider.reply("已按图片顺序核对。")
    result=send(web,QUESTION,profile=profile,**photos(web,channel))
    opts=dict(thread_id=result["thread_id"],profile=profile)
    assert all(x in str(provider.requests[-1]) for x in SOURCES)
    assert "sheet_styles" not in str(result)
    for q in ["改一下第一张表的工具名称","请核对三店数据是否一致"]:
        provider.reply("已按要求核对。")
        send(web,q,**opts)
        assert photo(JPEG,"jpeg") not in str(provider.requests[-1])
    # The earlier provider can still send the original flat table contract.
    provider.reply(fn("create_workbook",title=TITLE,columns=COLUMNS,rows=ROWS))
    provider.reply("工作簿已生成。")
    answer=send(web,"请将结果导出excel",**opts)
    assert answer["type"]=="done",answer
    assert len(answer["sources"])==1
    req=provider.requests[-2]
    params=next(t["function"]["parameters"] for t in req["tools"] if t["function"]["name"]=="create_workbook")
    assert "sheets" in params["properties"]["layout"]["properties"]
    assert not any(i in str(req) for i in [*SOURCES,photo(JPEG,"jpeg"),"thumbnail/"])
    assert "3 张工作表" in provider.facts()[-1]["data"]["layout"]
    f=answer["sources"][0]["file_id"]
    assert f not in str(provider.requests)
    inspect(web.c.get("/api/work/files/"+f).raise_for_status().content)
    provider.reply("参考了原模板。")
    response=send(web,"格式不对，我要我上传的照片那种格式",**opts)
    body=provider.requests[-1]["messages"]
    assert [x["image_url"]["url"] for x in body[-1]["content"][1:]]==[photo(JPEG,"jpeg")]*3
    assert not any(x in str(body) for x in SOURCES)
    assert not response["attachments"] and "base64," not in str(response)
    assert "历史模板缩略图" in body[0]["content"]
    provider.reply("不用模板。")
    send(web,"不用图片，导出普通明细",**opts)
    assert photo(JPEG,"jpeg") not in str(provider.requests[-1])
    web.use("S01")
    assert web.c.get("/api/work/files/"+f).status_code==404


def test_layout_styles_follow_group_names_and_can_override_colors():
    ordered=[dict(style,name=key) for style,key in zip(STYLES,["君如","智洁","君梦"])]
    ordered[0]["heading"]="示例公司投放表"
    table=excel.custom(COLUMNS,ROWS[6:]+ROWS[:6],TITLE)
    raw,detail=workbook_layout.render(table,dict(sheets=ordered,sheet_by="店铺",merge=["日期"]))
    assert "3 张工作表" in detail and detail.count("已纵向合并日期")==3
    inspect(raw,"示例公司投放表")
    assert table.rows==ROWS[6:]+ROWS[:6] and table.columns==COLUMNS


def test_reject_layout_before_save_and_retry_once(web,provider):
    first=dict(title="分表导出",columns=["部门","时间","款项","金额"],rows=[["业务","12月","首款",25],["业务","12月","二期",100]])
    provider.reply(fn("create_workbook",**first,layout=dict(sheet_by="不存在")))
    provider.reply(fn("create_workbook",**first,layout=dict(sheet_by="部门",merge=["时间"])))
    provider.reply("已生成。")
    msg=ask(web,"请按部门分表，合并单元格")
    assert len(msg["sources"])==1 and len(web.c.get("/api/work/files").json()["items"])==1
    assert len(provider.facts())==2 and not provider.facts()[0]["success"]
    assert "分表字段" in provider.facts()[0]["error"]
    assert "保存前" in provider.requests[-2]["messages"][0]["content"]
    assert any(s.get("recovered") for s in msg["steps"])
    doc=load_workbook(BytesIO(web.c.get("/api/work/files/"+msg["sources"][0]["file_id"]).content))
    assert doc.sheetnames==["业务"] and str(doc.active.merged_cells)=="A2:A3"


def test_custom_non_ad_template_preserves_labels_and_uses_safe_ratios():
    columns=["区域","季度","产品","发货","退货","退货率"]
    rows=[["西区","秋","=1+2",10,2,None],["西区","秋","https://example.invalid",30,2,None],
          ["西区","冬","小样",0,0,None],["东区","秋","测试品",None,None,None]]
    layout=dict(sheet_by="区域",merge=["季度"],sums=["发货","退货"],add_total=True,percentages=["退货率"],
                ratios=[dict(column="退货率",numerator="退货",denominator="发货")],
                sheets=[dict(header_fill="144A60",heading="=A2",total_fill="EEEEEE")])
    args=dict(layout=layout,columns=columns,rows=rows)
    check("create_workbook",args)
    raw,summary=workbook_layout.render(excel.custom(columns,rows,"资料"),layout)
    assert "已纵向合并季度" in summary
    wb=load_workbook(BytesIO(raw))
    for ws in wb:
        assert ws["A1"].data_type=="s" and ws["A1"].value=="=A2"
        assert ws["A2"].fill.fgColor.rgb.endswith("144A60")
    assert wb.active["B3"].value=="=1+2" and wb.active["B3"].data_type=="s"
    assert not wb.active["B4"].hyperlink
    assert not any("externalLink" in key for key in ZipFile(BytesIO(raw)).namelist())
    values=load_workbook(BytesIO(raw),data_only=True)
    assert values["西区"]["E6"].value==pytest.approx(.1)
    assert values["东区"]["C4"].value is None and values["东区"]["E4"].value is None


@pytest.mark.parametrize("layout",[
    {"sheet_by":"错误的分组列"},{"merge":["消耗"]},{"ratios":[{"column":"工具","numerator":"点击成本","denominator":"询盘成本"}]},
    {"sheets":[{"name":"a/b"},{"name":"a?b"}],"sheet_by":"工具"},
    {"sheets":[{"name":"智洁"},{"name":"智洁"},{"name":"君梦"}]},
])
def test_invalid_layout_refuses_to_drop_data(layout):
    with pytest.raises(Rule,match=".+") as caught:
        workbook_layout.render(excel.custom(COLUMNS,ROWS,TITLE),layout)
    assert caught.value.code=="WORKBOOK_LAYOUT"


def test_history_references_stay_in_scope_and_respect_new_photos(web,provider):
    provider.reply("收到。")
    msg=ask(web,QUESTION,**photos(web,"chat"))
    same=dict(thread_id=msg["thread_id"])
    for kwargs in ({},same|photos(web,"chat",STYLES[:1])):
        provider.reply("收到。")
        ask(web,"按图片格式导出",**kwargs)
        req=provider.requests[-1]
        assert photo(JPEG,"jpeg") not in str(req)
    provider.reply("查看模板。")
    ask(web,"按上传的照片格式填写",**same)
    assert len(provider.requests[-1]["messages"][-1]["content"])==2
    with db.Session.begin() as s:s.scalar(select(Provider)).version+=1
    provider.reply("新配置。")
    ask(web,"按上传的照片格式填写",**same)
    assert photo(JPEG,"jpeg") not in str(provider.requests[-1])
    assert not any(x in str(provider.requests[-1]) for x in SOURCES)


def test_style_cannot_transport_executable_content(web,provider):
    enable_vision()
    key=uid()
    for bad in ({"header_fill":"FF"},{"widths":[0,2]},{"heading":"=A1"},{"grid":"[external]"},{"rows":[[]]}):
        stage(web,key,SOURCES[0],expect=422,sheet_style=bad)
    for bad in ({"formula":"=D2*C2"},{"sheets":[{"heading":"Ok","url":"x"}]},{"sheets":[{"widths":[100000]}]}):
        with pytest.raises(ValueError):check("create_workbook",dict(layout=bad,columns=COLUMNS,rows=ROWS))
    for name,params in (("draw_chart",dict(columns=COLUMNS,rows=ROWS)),("create_workbook",dict(dataset="daily"))):
        with pytest.raises(ValueError):check(name,dict(params,layout={}))


def test_template_order_and_missing_computed_columns_depend_on_the_actual_window():
    request=chat_templates.from_photos(QUESTION,STYLES)
    stores=["1688君梦","1688智洁","1688君如"]
    rows=[[s,"全站推店",i*100,i*10,i] for i,s in enumerate(stores,1)]
    args=request.apply(dict(columns=["店铺","工具","消耗","点击次数","询盘量"],rows=rows),stores)
    layout=args["layout"]
    assert [sheet["name"] for sheet in layout["sheets"]]==["君如","智洁","君梦"]
    t=excel.custom(args["columns"],args["rows"],TITLE)
    with pytest.raises(Rule,match="统计日期"):
        workbook_layout.ad_template(t,layout,{"2026-12-21","2026-12-22"})
    period=workbook_layout.ad_template(t,layout,{"2026-12-15 至 2026-12-21"})
    raw,summary=workbook_layout.render(period,layout)
    assert "消耗300.00" in summary
    wb=load_workbook(BytesIO(raw),data_only=True)
    assert wb.sheetnames==["君如","智洁","君梦"]
    assert tuple(wb.active.values)[2]==(PERIOD,"全站推店",300,30,10,3,.1,100)
    assert wb["君梦"]["C2"].value==100
    assert workbook_layout.ad_template(t,{},set()) is t


def test_legacy_preview_and_layout_fallback_never_choose_a_different_history_turn(web,provider):
    provider.reply("已收到。")
    result=ask(web,QUESTION,**photos(web,"chat",[{}]))
    ref=result["attachments"][0]["preview"].split("/")[-2]
    same=dict(thread_id=result["thread_id"])
    for key,styles,should_apply in [(uid(),STYLES[:1],False),(ref,STYLES,False),(ref,STYLES[:1],True)]:
        provider.reply("本次只看格式。")
        ask(web,"按之前图片格式填写",prior_style=dict(turn=key,styles=styles),**same)
        messages=provider.requests[-1]["messages"]
        assert key not in str(messages)
        assert ("#FCE4D6" in messages[0]["content"])==should_apply
    provider.reply("另查。")
    provider.reply("尚未取得文件。")
    assert ask(web,"请把这个月销售台账导出Excel",**same).get("type")=="done"
    assert "历史模板缩略图" not in str(provider.requests[-1])
    assert "沿用同一会话之前的表格模板" not in str(provider.requests[-1])


def test_template_hints_never_expose_history_after_context_limit(web,provider):
    provider.reply("前面的图片。")
    first=ask(web,QUESTION,**photos(web,"chat"))
    for _ in range(6):
        provider.reply("已处理。")
        ask(web,"继续",thread_id=first["thread_id"])
    provider.reply("没有可用的旧图。")
    ask(web,"按之前图片的格式导出",thread_id=first["thread_id"])
    assert "base64," not in str(provider.requests[-1])
    assert "#FCE4D6" not in str(provider.requests[-1])


@pytest.mark.parametrize("text",["新建一个模板","帮我按另外一张表的模板导出","不用看旧照片，重新做份报表","模板要怎么做？","导出普通明细"])
def test_new_or_unrelated_work_never_forwards_previous_photos(web,provider,text):
    provider.reply("收到。")
    old=ask(web,QUESTION,**photos(web,"chat"))
    provider.reply("本次不带原图。")
    ask(web,text,thread_id=old["thread_id"])
    assert "base64," not in str(provider.requests[-1])
    assert "按图片顺序检测" not in str(provider.requests[-1])


def test_no_save_or_further_writes_after_two_preflight_errors(web,provider):
    table=dict(columns=["时间","产品"],rows=[["周一","产品甲"]])
    provider.reply(fn("create_workbook",**table,layout={"sheets":[{"header_fill":"红色"}]}))
    provider.reply(fn("create_workbook",**table,layout={"merge":["不存在"]}))
    provider.reply("格式未核对通过，文件未生成。")
    provider.reply("已达到安全修复次数，文件未生成。")
    reply=ask(web,"按模板导出工作表")
    assert reply["sources"]==[] and not web.c.get("/api/work/files").json()["items"]
    assert "六位十六进制" in provider.facts(1)[0]["error"]
    assert "create_workbook" in provider.tools(-2)
    assert "create_workbook" in provider.tools(-1)


@pytest.mark.parametrize("channel",["chat","agent1688"])
@pytest.mark.parametrize("intervening,export",[
    (None,"刚才的结果导出 Excel，三家店放同一张表"),
    ("换个话题，三家店只比较点击数","把结果导出 Excel"),
    ("不用样图，接下来只对比点击数","请将结果导出excel"),
])
def test_current_instructions_supersede_old_images(web,platform,provider,channel,intervening,export):
    allow3(web)
    send=shop if channel=="agent1688" else ask
    provider.reply("已看过样图。")
    first=send(web,QUESTION,**photos(web,channel))
    same=dict(thread_id=first["thread_id"])
    if intervening:
        provider.reply("按最新要求对比。")
        send(web,intervening,**same)
    data=[["君如",10],["智洁",20],["君梦",30]]
    provider.reply(fn("create_workbook",title="点击对比",columns=["店铺","点击数"],rows=data))
    provider.reply("已放在一张表。")
    result=send(web,export,**same)
    first_request=provider.requests[-2]["messages"]
    assert "base64," not in str(first_request) and "#FCE4D6" not in str(first_request)
    raw=web.c.get("/api/work/files/"+result["sources"][0]["file_id"]).raise_for_status().content
    book=load_workbook(BytesIO(raw),data_only=True)
    assert len(book.sheetnames)==1
    assert list(book.active.values)[-3:]==list(map(tuple,data))


def test_implicit_reference_requires_compatible_geometry_and_yields_to_new_layout():
    request=chat_templates.Request(tuple(STYLES),source=QUESTION,mode="hint")
    args=dict(columns=COLUMNS,rows=ROWS)
    assert len(request.apply(args)["layout"]["sheets"])==3
    for other in (args|dict(layout={}),args|dict(layout={"sheet_by":"工具"}),
                  args|dict(rows=ROWS[:2]),dict(columns=["店铺","工具"],rows=[["甲","工具甲"],["乙","工具乙"]])):
        assert request.apply(other)==other
    old=chat_templates.Request((dict(widths=[22,45],header_fill="#FFFF00"),),mode="hint")
    page=dict(name="人员",cells=[["姓名","工号"],["甲","001"]])
    assert old.apply(dict(worksheets=[page]))["worksheets"]==[page]
    assert old.apply(dict(worksheets=[page|dict(image=1)]))["worksheets"][0]["widths"]==[22,45]


def test_previous_images_can_supply_content_without_their_pagination(web,provider):
    provider.reply("已查看。")
    first=ask(web,QUESTION,**photos(web,"chat"))
    provider.reply(fn("create_workbook",columns=["店铺","工具"],rows=[["甲","一"],["乙","二"],["丙","三"]]))
    provider.reply("三组放在一张表。")
    result=ask(web,"参考之前的图片，把结果放到同一张表再导出。",thread_id=first["thread_id"])
    inputs=provider.requests[-2]["messages"]
    assert len(inputs[-1]["content"])==4 and "合成一张表" in inputs[0]["content"]
    assert "#FCE4D6" not in inputs[0]["content"] and not any(x in str(inputs) for x in SOURCES)
    raw=web.c.get("/api/work/files/"+result["sources"][0]["file_id"]).raise_for_status().content
    book=load_workbook(BytesIO(raw))
    assert len(book.sheetnames)==1 and book.active.max_column==2


def test_no_picture_blank_form_and_one_sheet_with_shop_and_tool_columns(web,provider):
    headers=["店铺","工具","维护人"]
    rows=[["甲","切管机","甲一"],["乙","电钻","乙二"]]
    for data in ([],rows):
        provider.reply(fn("create_workbook",columns=headers,rows=data,layout=dict(sheets=[dict(name="设备登记")])))
        provider.reply("已生成。")
        result=ask(web,"给我一张设备登记工作表，列是店铺、工具和维护人。"+("仅保留表头。" if not data else str(data)))
        assert "逐张辨别" not in provider.requests[-2]["messages"][0]["content"]
        book=load_workbook(BytesIO(web.c.get("/api/work/files/"+result["sources"][0]["file_id"]).content))
        assert book.sheetnames==["设备登记"]
        assert list(book.active.values)==[tuple(headers),*map(tuple,data)]


def test_explicit_comparison_keeps_store_column_and_requested_metrics():
    # Eight columns including the shop are not the eight-column per-shop monitor.
    columns=COLUMNS[:-1]
    rows=[row[:-1] for row in [ROWS[0],ROWS[4],ROWS[6]]]
    table=excel.custom(columns,rows,"自选指标")
    layout=dict(sheets=[dict(widths=[90]*len(columns))])
    assert workbook_layout.ad_template(table,layout,{"2026-12-15 至 2026-12-21"}) is table
    raw,_=workbook_layout.render(table,layout)
    book=load_workbook(BytesIO(raw))
    assert len(book.sheetnames)==1 and book.active.max_row==4
    assert list(book.active.values)[0]==tuple(columns)
    combined=excel.custom(COLUMNS,[ROWS[0],ROWS[1],ROWS[6]],"店铺对比")
    raw,_=workbook_layout.render(combined,{})
    sheet=load_workbook(BytesIO(raw),data_only=True).active
    assert sheet.max_row==4 and not sheet.merged_cells.ranges
    assert tuple(sheet.values)[1]==("君如",PERIOD,"SKA-个性化解决方案",20,5,4,1,.2,20)
    assert sheet["H2"].number_format=="0.00%"

