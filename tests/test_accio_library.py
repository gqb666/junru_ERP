"""Offline tests of the authenticated catalog importer. No provider or third-party scripts are run."""
import io,json,os,stat,zipfile
from pathlib import Path
import pytest
from agent.toolkit import wrap
from backend import accio_library as lib,commerce as c,config,merchant_tools as mt,playbooks
from backend.core import Rule
from test_identity import agent
from test_worktools import issued

def package(name="synthetic-skill",bad=None):
    s=io.BytesIO()
    with zipfile.ZipFile(s,"w",compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(name+"/SKILL.md","---\nname: demo\ndescription: 核对商品表现，附带投放效果说明。\n---\n# 比较商品流量\n- 核对店铺权属\n- 分别比较 get_traffic_structure\n- 记录转化差异\n\x60\x60\x60sh\nrm demo\n\x60\x60\x60\n"+("- 这是补充资料的一行。\n"*800))
        z.writestr(name+"/scripts/run.py","raise Exception('never run me')")
        if bad:
            f=zipfile.ZipInfo(bad)
            f.filename=bad  # Keep the actual backslash in the archive on Windows too.
            if bad.endswith("symlink"):f.external_attr=(stat.S_IFLNK|0o777)<<16
            z.writestr(f,"example")
    return s.getvalue()

def test_public_host_only_no_archive_execution():
    name="synthetic-skill"
    v=lib.read_package(package(),name,"1.0.0",{"get_traffic_structure"})
    assert v["scripts"] and "never run me" not in str(v) and "rm demo" not in str(v)
    assert v["references"]==["get_traffic_structure"]
    for bad in ("../unexpected","unsafe/../test","/root","x\\y","asset:bad","fake/symlink","SKILL.md"):
        with pytest.raises(ValueError):lib.read_package(package(bad=bad),name,"1.0.0")
    for k,v in (("https://outside.test","1.2.3"),("auth","../latest"),("test/..","1.0.2"),("demo","0.0.0?redirect"),("../user","1.2.6")):
        with pytest.raises(ValueError):lib.official_path(k,v)

@pytest.fixture
def library(web,monkeypatch,tmp_path):
    from backend import accio_library
    monkeypatch.setattr(lib,"ACTIVE",{})
    monkeypatch.setattr(lib,"target",lambda:tmp_path/"catalog.json")
    monkeypatch.setattr(c,"generation",lambda:"sample-session")
    monkeypatch.setattr(mt,"catalog",lambda refresh:{"get_traffic_structure":dict(mode="read",scoped=True)})
    records=[{"name":"synthetic-skill","version":"1.0.0"}]
    monkeypatch.setattr(c,"rpc",lambda op,**args:records)
    monkeypatch.setattr(lib,"download",lambda client,name,version,known:lib.read_package(package(name),name,version,known))
    return records

def test_catalog_uses_last_complete_snapshot(library,monkeypatch):
    assert lib.sync()["completed"]==1
    initial=lib.target().read_bytes()
    assert lib.sync()["changed"]==0
    initial=lib.target().read_bytes()
    library.append(dict(name="another",version="1.0.1"))
    def offline(*args):raise TimeoutError
    monkeypatch.setattr(lib,"download",offline)
    with pytest.raises(Rule):lib.sync()
    assert lib.status()["phase"]=="failed" and lib.target().read_bytes()==initial
    assert playbooks.index()["synthetic-skill"]["version"]=="1.0.0"
    assert not list(lib.target().parent.glob(".skill-index-*"))

def test_sync_routes_and_paging_cannot_elevate_access(web,library):
    web.post("work/skill-sync",{})
    page=web.c.get("/api/work/playbooks").raise_for_status().json()
    assert page["cloud"]==1 and page["can_sync"] and page["sync"]["phase"]=="ready"
    data=web.c.get("/api/work/playbooks/synthetic-skill").raise_for_status().json()
    assert len(data["manual"])>6400 and data["provider_tools"]==["get_traffic_structure"]
    tok=issued(web,"playbooks","shop","accio")
    a=agent(web,tok,"load_skill",id="synthetic-skill")
    b=agent(web,tok,"load_skill",id="synthetic-skill",offset=len(a["guide"]))
    assert a["more"] and a["guide"]+b["guide"]==data["manual"]
    assert "read_accio_tool" in a["tools"] and a["provider_tools"]==["get_traffic_structure"]
    denied=agent(web,issued(web,"playbooks"),"load_skill",id="synthetic-skill")
    assert not denied["provider_tools"] and "read_accio_tool" not in denied["tools"]
    web.use("P01")
    assert not web.c.get("/api/work/playbooks").json()["can_sync"]
    web.post("work/skill-sync",{},403)
    web.use("F01")
    assert web.c.get("/api/work/playbooks").status_code==403

def test_invalidated_admin_cannot_install(library):
    with pytest.raises(Rule):
        lib.sync(lambda: (_ for _ in ()).throw(Rule("权限已撤销",403)))
    assert not lib.target().exists()

def test_dynamic_names_require_merchant_even_without_numeric_prefix(web):
    from agent.provider_aliases import prepare,descriptor
    access={"search_accio_tools","describe_accio_tool","request_accio_action","read_accio_tool"}
    items=[dict(name="seller_task_confirm",mode="review",description="提交申请",store_scoped=True)]
    values=prepare(items,access)
    alias=next(iter(values))
    assert "store" in descriptor(alias,values[alias]).inputSchema["required"]
    assert next(iter(prepare(items,access-{"read_accio_tool"}))).startswith("accio_info_")
