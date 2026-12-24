"""No shop data. Exercise registry, definitions, approval and real offline artifacts."""
from pathlib import Path

import pytest
from agent.toolkit import TOOLS, check
from backend import db, skill_hub
from backend.core import Rule
from test_agent import ask, fn, post, provider
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3

HTML = "1688-common-html-report-generator"


@pytest.mark.parametrize("as_shop", [False, True])
def test_chat_executes_official_html_in_isolated_directory(web, provider, platform, as_shop):
    allow3(web)
    script = "scripts/generate.py"
    skill = skill_hub.get(HTML)
    assert skill["status"] == "ready" and skill["credentials"] == []
    provider.reply(fn("load_skill", id=HTML))
    provider.reply(fn("run_skill_script", skill_name=HTML, script_path=script))
    provider.reply("已生成本地报告。")
    result=(shop if as_shop else ask)(web, "运行本地报告示例，给我 HTML")
    assert result["type"] == "done" and not platform.calls
    assert script in provider.facts()[0]["data"]["scripts"]
    assert provider.facts()[-1]["success"], provider.facts()[-1]
    assert result["delivery"] == dict(status="delivered",files=1)
    src, = [s for s in result["sources"] if s.get("file_id")]
    assert src["file_kind"] == "html"
    download=web.c.get("/api/work/files/"+src["file_id"]).raise_for_status()
    assert "验证报告" in download.content.decode()
    assert not (Path(skill["path"])/"template-test-py.html").exists()


def test_all_guide_pages_and_reference_files_obey_schema():
    rows = [i for i in skill_hub.scan() if i["source"] == "official_1688"]
    assert len(rows) == 16
    for item in rows:
        assert 1 < len(item["description"]) <= 240
        offset=0
        while True:
            page = skill_hub.load(item["id"],offset,item=item)
            check("load_skill",dict(trace_id="test",source="demo",data=page),True)
            if not page["more"]:break
            offset += len(page["guide"])
        for path in page["references"]:
            content = skill_hub.load(item["id"],reference=path,item=item)
            assert content["guide"].strip()
        assert "path" not in page


def test_skill_script_required_parameters_and_write_confirmation(web, provider, monkeypatch):
    assert set(TOOLS["run_skill_script"]["inputSchema"]["required"]) == {"skill_name","script_path"}
    calls=[]
    monkeypatch.setattr(skill_hub,"run",lambda *args:calls.append(args))
    provider.reply(fn("run_skill_script",skill_name="1688-item-one-click",script_path="cli.py",args=["--help"]))
    events=post(web,"演示操作")
    assert any(e["type"]=="approval_required" for e in events)
    assert not calls


@pytest.mark.parametrize("as_shop", [False, True])
def test_direct_selection_uses_registered_id_and_existing_grants(web, provider, platform, as_shop):
    allow3(web)
    provider.reply(fn("load_skill", id=HTML))
    provider.reply("已读取报告说明。")
    result = (shop if as_shop else ask)(web, "按选择的技能处理", skill="hub:" + HTML)
    assert result["skill"] == skill_hub.get(HTML)["name"][:50]
    request = provider.requests[0]
    assert HTML in request["messages"][0]["content"]
    assert any(t["function"]["name"] == "web_search" for t in request["tools"])
    assert provider.facts()[0]["data"]["id"] == HTML and not platform.calls


def test_selection_cannot_restore_disabled_or_inaccessible_skill(web, provider):
    post(web, skill="hub:../arbitrary", status=404)
    web.post("work/skill-hub-state", dict(id=HTML, enabled=False))
    post(web, skill="hub:" + HTML, status=404)
    web.use("S01")
    post(web, skill="hub:" + HTML, status=403)
    assert not provider.requests


def test_reference_must_belong_to_current_skill():
    with pytest.raises(Rule):
        skill_hub.load(HTML, reference="../1688-item-select/SKILL.md")


def test_jst_receives_temporary_credentials_without_writing_profiles(web, provider, monkeypatch):
    import shutil
    if not shutil.which("node"):
        pytest.skip("requires node to execute the upstream mjs")
    from test_langgraph import prepare
    web.post("work/skill-credentials",{"JST_APP_KEY":"dummy1","JST_APP_SECRET":"dummy2","JST_ACCESS_TOKEN":"dummy3"})
    turn=prepare(web,"仅检查聚水潭配置名称")
    result=skill_hub.run(turn,dict(skill_name="1688-shop-jushuitan-erp",script_path="scripts/jst_erp.mjs",
                                   args=["list-profiles"]))
    assert "default" in result["stdout"] and "dummy" not in str(result)
