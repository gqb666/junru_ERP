from io import BytesIO
from zipfile import ZipFile,ZIP_DEFLATED
from openpyxl import Workbook
from backend import upload_validation,artifacts,extract
from backend.core import Rule
import pytest


def make_sheet():
    target=BytesIO()
    wb=Workbook()
    wb.active.append(["表头","单号"])
    wb.active.append(["资料","012345"])
    wb.save(target)
    return target.getvalue()


def modified(name,content):
    edited=BytesIO()
    with ZipFile(BytesIO(make_sheet())) as archive,ZipFile(edited,"w",ZIP_DEFLATED) as out:
        for key in archive.namelist():
            if key!=name:out.writestr(key,archive.read(key))
        out.writestr(name,content)
    return edited.getvalue()


@pytest.mark.parametrize("name,content",[
    ("xl/vbaProject.bin",b"fixture"),("xl/macroSheets/one.xml",b"<test/>"),
    ("xl/../notes.xml",b"<note/>"),("XL/WORKBOOK.xml",b"<test/>"),
    ("xl/_rels/test.xml.rels",b"<Relationships><Relationship TargetMode='External' Target='https://example.invalid'/></Relationships>"),
    ("[Content_Types].xml",b"<Types><Override ContentType='application/vnd.ms-excel.sheet.macroEnabled.main+xml'/></Types>"),
    ("xl/notes.xml",b"<!DOCTYPE test><test/>")])
def test_all_office_upload_paths_reject_disallowed_content(web,name,content):
    blob=modified(name,content)
    for endpoint in ("work/upload","assistant/read-file","work/ad-preview?month=2027-09&store=1688君如"):
        res=web.c.post("/api/"+endpoint,files={"file":("客户订单.xlsx",blob)})
        assert res.status_code==422,(endpoint,res.text)
    assert not web.c.get("/api/work/files").json()["items"]


def test_signature_text_and_size():
    raw=make_sheet()
    assert "012345" in extract.from_file("表格.XLSX",raw)
    assert "012345" in artifacts.plain("表格.xlsx",raw)
    assert "销售" in artifacts.plain("资料.csv","销售,询盘".encode("gb18030"))
    for name,blob in (("test.pdf",raw),("test.xlsx",b"123"),("test.txt",raw),("test.csv",b"%PDF-fake"),
                      ("test.txt",b"123\x00"),("test.pdf",b"%PDF-1.6\n/JavaScript\n%%EOF")):
        for parser in (extract.from_file,artifacts.plain):
            with pytest.raises(Rule):parser(name,blob)
    with pytest.raises(Rule):upload_validation.spreadsheet(raw,3)
    with pytest.raises(Rule):upload_validation.spreadsheet(modified("xl/extra.txt",b"x"*(32*1024**2)))


def test_personal_file_read_preview_and_delete_have_identical_scope(web):
    item=web.c.post("/api/work/upload",files={"file":("个人.csv",b"a,b\n2,3")}).json()["file_id"]
    path="/api/work/files/"+item
    assert web.c.get(path).status_code==web.c.get(path+"/preview").status_code==200
    web.use("S02")
    assert web.c.get("/api/work/files").json()["items"]==[]
    for suffix in ("","/preview"):
        unknown=web.c.get("/api/work/files/"+"f"*32+suffix)
        denied=web.c.get(path+suffix)
        assert unknown.status_code==denied.status_code==404 and unknown.json()["error"]==denied.json()["error"]
    web.post("work/remove",dict(id=item),404)
    web.launch()
    assert web.c.get(path).status_code==200
