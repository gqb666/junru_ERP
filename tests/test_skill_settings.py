"""The immutable built-in tree stays available while another bundle is staged."""
from pathlib import Path
import json
import pytest
from backend import skill_hub
from test_agent import provider, ask, fn
from test_commerce import platform
from test_store_analytics import allow3
from scripts import sync_skills

NAME = "1688-common-html-report-generator"


def test_center_toggle_updates_runtime_and_does_not_expose_paths(web, provider):
    def center():
        data = web.c.get("/api/work/skill-center").raise_for_status().json()
        return next(r for r in data["items"] if r["id"] == NAME)
    assert "path" not in center()
    web.post("work/skill-hub-state",dict(id=NAME,enabled=False))
    assert center()["status"] == "disabled"
    provider.reply(fn("search_capabilities",query=NAME))
    provider.reply("未启用。")
    ask(web,"查找生成器")
    assert NAME not in str(provider.facts()[-1]["data"])
    web.post("work/skill-hub-state",dict(id=NAME,enabled=True))
    assert center()["status"] == "ready"
    web.use("S01")
    web.post("work/skill-hub-state",dict(id=NAME,enabled=False),403)


def test_store_credential_status_is_scoped_and_never_returns_a_key(web,platform):
    allow3(web)
    url="/api/work/skill-center"
    center=web.c.get(url).json()
    assert center["can_sync"] and len(center["stores"]) == 3
    name, other = center["stores"][:2]
    web.post("work/skill-credentials",dict(store=name,ALI_1688_AK="test-value-only"))
    updated=web.c.get(url,params={"store":name}).json()
    assert updated["credentials"]["ALI_1688_AK"] and "test-value-only" not in str(updated)
    assert not web.c.get(url,params={"store":other}).json()["credentials"]["ALI_1688_AK"]
    web.post("work/skill-credentials",dict(store="失效店铺",ALI_1688_AK="test-value-only"),403)


def test_sync_rechecks_access_and_switches_only_complete_version(tmp_path, monkeypatch):
    def download(item,dest):
        dest.mkdir(parents=True)
        (dest/"SKILL.md").write_text("# 示例", encoding="utf8")
    monkeypatch.setattr(sync_skills,"download",download)
    sync_skills.sync([NAME],runtime=tmp_path)
    before=(tmp_path/"active.json").read_text("utf8")
    key=json.loads(before)[NAME]
    assert (tmp_path/"releases"/key/NAME/"SKILL.md").is_file()
    def reject(*_):
        raise ValueError("样例同步失败")
    monkeypatch.setattr(sync_skills,"download",reject)
    with pytest.raises(ValueError):
        sync_skills.sync([NAME],runtime=tmp_path)
    assert (tmp_path/"active.json").read_text("utf8")==before
