"""Local execution of fixed, synthetic fixtures only. No production worker access."""
import json
from io import BytesIO
import subprocess
import sys

import pytest
from openpyxl import load_workbook

from backend import cloud,programs
from backend.core import Rule
from test_agent import ask,fn,provider
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3
from test_personal_workspace import add


DRAW="""pixels=bytes([32,128,99])*32*16
emit_png('折线.png',32,16,pixels)
print(32*16)"""
MANY="""emit_file('记录.md','工件已复核')
emit_file('报价.csv','产品,成本\\n示例,12\\n=1+2,-3')
emit_workbook('报价.xlsx',[dict(title='库存',columns=['品名','库存'],rows=[['测试',2]])])"""
DOC="""assert documents[0]['name']=='商品.txt'
emit_file('检查.txt',documents[0]['content'].decode().upper())"""
BROKEN="""emit_file('第一项.txt','完成')
emit_file('图片.png',b'not a png')"""


def synthetic(job):
    assert job["entry"]=="program" and job["code"]==programs.RUNTIME
    assert job["data"]["source"] in (DRAW,MANY,DOC,BROKEN)
    result=subprocess.run([sys.executable,"-IBS","-X","utf8","-c","import json,sys\ndata=json.load(sys.stdin)\n"+programs.RUNTIME],
        input=json.dumps(job["data"]).encode(),capture_output=True,timeout=5,check=True)
    return dict(engine="cloud-python",stdout=result.stdout.decode("utf8"))


@pytest.mark.parametrize("channel",[True,False])
def test_model_script_delivers_real_image_and_checks_completion(web,provider,platform,monkeypatch,channel):
    allow3(web)
    monkeypatch.setattr(cloud,"request",synthetic)
    folder=add(web,"出图")["id"]
    provider.reply(fn("execute_script",code=DRAW))
    provider.reply("已生成图片。")
    out=(shop if channel else ask)(web,"请用Python绘制图形，导出图片给我",folder=folder)
    assert out["type"]=="done"
    assert "body" not in str(provider.facts()[-1])
    file,=out["sources"]
    assert file["file_kind"]=="png" and file["title"]=="折线.png"
    url="/api/work/files/"+file["file_id"]
    image=web.c.get(url+"/image")
    assert image.headers["content-type"]=="image/png"
    assert programs.png(image.content)==(32,16) and image.content==web.c.get(url).content
    assert web.c.get("/api/work/files").json()["items"][0]["folder"]==folder
    assert not platform.calls
    web.use("S01")
    assert web.c.get(url+"/image").status_code==404


def test_project_shell_png_preview_is_readable(web):
    from pathlib import Path
    from backend import artifacts,db
    from backend.models import User

    with db.Session() as s:
        user=s.get(User,"U0")
        item=artifacts.save(user,"项目图表.png",Path("web/public/junru-icon.png").read_bytes(),"project")
    response=web.c.get("/api/work/files/"+item["id"]+"/image")
    assert response.status_code==200 and response.headers["content-type"]=="image/png"


def test_script_returns_several_products_including_workbook_with_preview(web,provider,monkeypatch):
    monkeypatch.setattr(cloud,"request",synthetic)
    provider.reply(fn("execute_script",code=MANY))
    provider.reply("完成。")
    out=ask(web,"按商品输出三个文件")
    by_kind={s["file_kind"]:s for s in out["sources"]}
    assert set(by_kind)=={"xlsx","csv","md"}
    def content(kind):return web.c.get("/api/work/files/"+by_kind[kind]["file_id"]).content
    assert load_workbook(BytesIO(content("xlsx"))).active["B4"].value==2
    assert "'=1+2,-3" in content("csv").decode("utf8")
    ref=out["details"]
    assert web.post("chat/table",dict(turn=ref["turn"],book=0,index=0))["rows"]==[["测试",2]]
    assert len(web.c.get("/api/work/files").json()["items"])==3


def test_bad_image_recovers_without_ghost_outputs(web,provider,monkeypatch):
    monkeypatch.setattr(cloud,"request",synthetic)
    provider.reply(fn("execute_script",code=BROKEN))
    provider.reply(fn("execute_script",code=DRAW))
    provider.reply("完成。")
    out=ask(web,"生成一张 PNG")
    assert len(out["sources"])==len(web.c.get("/api/work/files").json()["items"])==1
    assert "无法解码" in str(provider.facts()[0])
    assert any(s.get("recovered") for s in out["steps"])


def test_only_selected_documents_reach_program(web,provider,monkeypatch):
    monkeypatch.setattr(cloud,"request",synthetic)
    doc=web.c.post("/api/work/upload",files={"file":("商品.txt",b"hello","text/plain")}).json()
    provider.reply(fn("execute_script",code=DOC,attachments=[1]))
    provider.reply("已输出。")
    out=ask(web,"将附件转为大写。",file_ids=[doc["file_id"]])
    assert web.c.get("/api/work/files/"+out["sources"][0]["file_id"]).content==b"HELLO"
    assert "hello" not in str(provider.requests)


def test_png_validation_rejects_partial_and_bad_crc():
    payload=synthetic(dict(code=programs.RUNTIME,entry="program",data=dict(source=DRAW,documents=[],input=[])))
    import base64
    png=base64.b64decode(json.loads(payload["stdout"])["outputs"][0]["body"])
    for invalid in (png[:20],png[:-5]+b"abcde",png+b"x",png[:42]+b"x"+png[43:]):
        with pytest.raises(Rule):programs.png(invalid)


def test_csv_export_does_not_force_an_excel_file(web,provider,monkeypatch):
    code="emit_file('对照.csv','渠道,数量\\n店铺,3')"
    def execute(job):
        assert job["data"]["source"]==code
        result=subprocess.run([sys.executable,"-IBS","-X","utf8","-c","import json,sys\ndata=json.load(sys.stdin)\n"+programs.RUNTIME],
             input=json.dumps(job["data"]).encode(),capture_output=True,timeout=5,check=True)
        return dict(stdout=result.stdout.decode(),engine="cloud-python")
    monkeypatch.setattr(cloud,"request",execute)
    provider.reply(fn("execute_script",code=code))
    provider.reply("已保存。")
    r=ask(web,"请用 Python 计算并导出 CSV，不要做 Excel。")
    assert len(provider.requests)==2 and not r.get("incomplete")
    assert [s["file_kind"] for s in r["sources"]]==["csv"]
    assert [s["file_kind"] for s in r["sources"]]==["csv"]


def test_require_each_explicit_output_and_exclude_input_extensions(web,provider,monkeypatch):
    provider.reply("可以先检查输入格式。")
    example=ask(web,"从输入.xlsx 读取，另存为文件名.csv 的思路怎么写？不用导出 CSV，只需要一句话。")
    assert example["delivery"] == dict(status="answered", files=0) and len(provider.requests)==1
    provider.reply(fn("task_plan",items=[
        dict(title="另存为 "+kind,proof="file",file=kind) for kind in ("csv","md","xlsx")]))
    monkeypatch.setattr(cloud,"request",synthetic)
    provider.reply(fn("execute_script",code=MANY))
    provider.reply("已交付。")
    result=ask(web,"请导出 CSV、Markdown 和 Excel 文件")
    assert result["type"]=="done" and {s["file_kind"] for s in result["sources"]}=={"csv","md","xlsx"}
    assert len(result["plan"])==3 and all(row["done"] for row in result["plan"])
