"""Employee lifecycle, folder ownership, moves and legacy files."""
import json
import pytest
from sqlalchemy import select,delete
from backend import artifacts,db,config, workspace_files as folders
from backend.models import User, PersonalFolder,uid
from test_agent import provider, ask, fn


def tree(web):
    req=web.c.get("/api/work/folders")
    assert req.status_code==200
    return req.json()


def add(web,name,parent=""):
    return web.post("work/folders",dict(action="create",name=name,parent=parent))


def test_roots_assigned_on_account_creation_and_idempotent_upgrade(web):
    with db.Session() as s:
        accounts=list(s.scalars(select(User.id)))
        roots=list(s.scalars(select(PersonalFolder).filter_by(parent_id="")))
        assert set(accounts)=={r.actor_id for r in roots}
        assert all(folders.storage(r.actor_id,r.id).is_dir() for r in roots)
    person=web.cmd("user",name="测试员工",username="new-member",role="sales",team="一组",
        department_id="sales",password="Strong-Test-9701")["id"]
    key=folders.root_key(person)
    with db.Session.begin() as s:
        assert s.get(PersonalFolder,key).actor_id==person and folders.storage(person,key).is_dir()
        s.execute(delete(PersonalFolder).where(PersonalFolder.id==key))
    db.init()
    db.init()
    with db.Session() as s:
        assert s.get(PersonalFolder,key).actor_id==person
        assert len(list(s.scalars(select(PersonalFolder))))==len(accounts)+1
    web.cmd("user",id=person,name="已更名",version=1,role="sales",team="一组",department_id="sales")
    with db.Session() as s:assert folders.resolve(s,s.get(User,person)).id==key


def test_nested_workspaces_conflicts_and_ownership(web):
    root=tree(web)["root"]
    a=add(web,"客户报价",root)
    b=add(web,"2026",a["id"])
    assert b["parent"]==a["id"] and folders.storage("U0",b["id"]).is_dir()
    web.post("work/folders",dict(action="create",name="2026",parent=a["id"]),409)
    web.post("work/folders",dict(action="move",id=a["id"],parent=b["id"],version=1),409)
    web.post("work/folders",dict(action="remove",id=a["id"],version=1),409)
    web.post("work/folders",dict(action="rename",id=root,name="替换",version=1),403)
    for bad in ("..","../config",r"C:\Users","a/b","\\\\server","x\nabc","<script>"):
        web.post("work/folders",dict(action="create",name=bad),422)
    web.use("S01")
    other=tree(web)
    assert other["root"]!=root and len(other["folders"])==1
    web.post("work/folders",dict(action="create",name="子目录",parent=a["id"]),404)
    web.post("work/folders",dict(action="rename",name="更改",id=b["id"],version=1),404)
    web.use("U0")
    b2=web.post("work/folders",dict(action="move",parent=root,id=b["id"],version=1))
    assert b2["parent"]==root
    web.post("work/folders",dict(action="rename",name="新名字",id=b["id"],version=1),409)
    web.post("work/folders",dict(action="remove",id=b["id"],version=b2["version"]))
    assert b["id"] not in str(tree(web))


def test_artifact_move_version_and_backward_compatibility(web):
    key=add(web,"周报")["id"]
    doc=web.post("work/tool",dict(tool="write_file",folder=key,args=dict(name="内容.md",content="内部材料")))
    doc_id=doc["file_id"]
    url="/api/work/files"
    item=web.c.get(url).json()["items"][0]
    assert item["folder"]==key
    web.post("work/folders",dict(action="remove",id=key,version=1),409)
    web.post("work/organize",dict(id=doc_id,folder="",name="内容.txt",version=1),422)
    web.post("work/organize",dict(id=doc_id,folder="",name="已确认.md",version=1))
    web.post("work/organize",dict(id=doc_id,folder=key,version=1),409)
    web.post("work/folders",dict(action="remove",id=key,version=1))
    assert web.c.get(url+"/"+doc_id).content.decode()=="内部材料"
    with db.Session() as s:
        u=s.get(User,"U0")
        base=artifacts.home(u)
        meta=artifacts.metadata(base,doc_id)
        del meta["folder"],meta["version"]
        (base/(doc_id+".meta")).write_text(config.encrypt(json.dumps(meta)),encoding="ascii")
    assert web.c.get(url).json()["items"][0]["folder"]==""
    web.use("S02")
    web.post("work/organize",dict(id=doc_id,folder="",version=1),404)
    assert web.c.get(url+"/"+doc_id).status_code==404


def test_chat_output_uses_current_folder_and_never_another_owner(web,provider):
    from test_agent import post
    folder=add(web,"季度分析")["id"]
    provider.reply(fn("create_workbook",title="模拟项目",columns=["项目"],rows=[["设备"]]))
    provider.reply("已生成。")
    ask(web,"帮我做一个项目表",folder=folder)
    assert web.c.get("/api/work/files").json()["items"][0]["folder"]==folder
    web.use("P01")
    post(web,"查询",status=404,folder=folder)


def test_manual_upload_cannot_enter_employee_workspace(web,provider):
    folder=add(web,"合同复核")["id"]
    file={"file":("询价.txt",b"temporary")}
    assert web.c.post("/api/work/upload",files=file,data=dict(folder=folder)).status_code==403
    inp=web.c.post("/api/work/upload",files=file).json()["file_id"]
    assert web.c.get("/api/work/files").json()["items"]==[]
    web.post("work/organize",dict(id=inp,version=1,folder=folder),403)
    provider.reply(fn("read_file",attachment=1))
    provider.reply("收到本轮文档。")
    ask(web,"解释本轮附件内容",file_ids=[inp],folder=folder)
    assert provider.facts()[0]["data"]["text"]=="temporary"
    assert web.c.get("/api/work/files").json()["items"]==[]
    web.use("S01")
    web.post("work/tool",dict(tool="write_file",args=dict(name="test.md",content="不可直接写入")),403)
