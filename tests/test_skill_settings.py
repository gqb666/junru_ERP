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


def test_builtin_1688_skills_and_playbooks_are_visible_in_the_library(web, monkeypatch):
    from backend import playbooks
    rows = {sid: dict(id=sid, title=sid, summary="内置方法", category="1688", guide="测试",
                      mode="mapped", tools=[], references=[], version="test", scripts=False,
                      manual="测试", shortened=False)
            for sid in ("1688-shop-daily-report", "1688-shop-operate", "1688-product-analysis")}
    monkeypatch.setattr(playbooks, "index", lambda: rows)
    items = web.c.get("/api/work/skill-center").raise_for_status().json()["items"]
    official = [row for row in items if row["source"] == "official_1688"]
    assert {row["id"] for row in official} == {
        "1688-finance-tax", "1688-common-html-report-generator", "cha88-company-report-skill"}
    assert all(row["status"] == "ready" and not row["missing"] for row in official)

    builtin = {row["id"]: row for row in items if row["source"] == "builtin"}
    assert {"marketing", "shop_report"} <= set(builtin)
    assert builtin["shop_report"]["channel"] == "chat"

    # The 1688 guides were previously only reachable through the retired
    # extension-skills screen. They now appear in the main library with an
    # explicit native origin and the correct assistant channel.
    for sid in ("1688-shop-daily-report", "1688-shop-operate", "1688-product-analysis"):
        row = builtin[sid]
        assert row["playbook"] and row["channel"] == "agent1688"
        assert row["status"] == "ready" and row["access"] == "readonly"
    assert sum(bool(row.get("playbook")) for row in builtin.values()) == len(rows)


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
