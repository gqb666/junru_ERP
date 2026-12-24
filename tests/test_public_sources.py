"""Exercise the same search/inspection path as the two chat entry points."""
import pytest
from backend import web_tools
from test_agent import ask, fn, provider
from test_commerce import platform
from test_store_analytics import allow3
from test_shop_agent import shop
from test_chat_inspection import handle


@pytest.mark.parametrize("store", [False, True])
def test_missing_date_and_excerpt_are_not_failed_searches(web, provider, platform, store, monkeypatch):
    allow3(web)
    row = dict(title="指引", url="https://example.org/manual", source="test", published_at="", snippet="")
    monkeypatch.setattr(web_tools, "_provider", lambda *a:[row])
    provider.reply(fn("web_search", query="产品手册"))
    provider.reply("公开资料有一条。")
    result = (shop if store else ask)(web, "搜索产品手册")
    step = next(s for s in result["steps"] if s.get("tool") == "web_search")
    assert step["status"] == "done" and "1 条网页" in step["summary"]
    assert result["sources"][0]["url"] == row["url"]
    endpoint = "chat/1688/step" if store else "chat/step"
    assert row["url"] in str(web.post(endpoint, handle(step)))
    assert not platform.calls


def test_offline_search_returns_failure_to_model_that_can_switch_sources(web, provider, monkeypatch):
    monkeypatch.setattr(web_tools, "_provider", lambda *args: None)
    def offline(*args, **kwargs):
        raise OSError("simulated offline")
    monkeypatch.setattr(web_tools, "_request", offline)
    monkeypatch.setattr(web_tools, "fetch", lambda url,max_chars:dict(
        url=url,title="资料",text="可见内容",markdown="可见内容",truncated=False,source="web_fetch"))
    provider.reply(fn("web_search",query="产品"))
    provider.reply(fn("web_fetch",url="https://example.org/"))
    provider.reply("从提供的链接取得正文。")
    msg = ask(web, "检索产品，也可查 https://example.org/")
    search, fetch = provider.facts()
    assert not search["success"] and search["error_code"] == "WEB_UNAVAILABLE"
    assert "web_fetch" in provider.tools(1) and fetch["success"]
    assert len(msg["sources"]) == 1 and msg["sources"][0]["tool"] == "web_fetch"
    assert "草稿" not in str(msg["steps"])


def test_fallback_url_and_result_are_consumable(web, provider, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(web_tools,"_provider",lambda *a:None)
    page='<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fmanual">资料</a>'
    monkeypatch.setattr(web_tools,"_request",lambda *a,**kw:("https://example.org",SimpleNamespace(text=page)))
    provider.reply(fn("web_search",query="资料"))
    provider.reply("找到。")
    result=ask(web,"查资料")
    assert result["sources"][0]["url"]=="https://example.org/manual"
