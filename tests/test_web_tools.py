import pytest
from backend import web_tools
from backend import project_shell
from backend import shop_agent
from backend.core import Rule


def test_web_search_returns_structured_results_without_api_key(monkeypatch):
    class Response:
        text='<a class="result__a" href="https://example.com/a">公开标题</a>'
        content=text.encode()
        status_code=200
        headers={}
        def raise_for_status(self):pass
    monkeypatch.setattr(web_tools,"_provider",lambda *args:None)
    monkeypatch.setattr(web_tools,"_request",lambda *args,**kwargs:("https://html.duckduckgo.com/html/",Response()))
    result=web_tools.search("君如协同",1)
    assert result["results"][0]["url"]=="https://example.com/a"
    assert result["results"][0]["source"]=="duckduckgo"


def test_web_search_returns_structured_empty_result_when_public_fallback_is_unreachable(monkeypatch):
    def fail(*args,**kwargs):raise OSError("network unavailable")
    monkeypatch.setattr(web_tools,"_provider",lambda *args:None)
    monkeypatch.setattr(web_tools,"_request",fail)
    result=web_tools.search("测试",3)
    assert result=={"query":"测试","results":[],"source":"public_search_unavailable"}


def test_bocha_uses_post_body_and_parses_web_pages(monkeypatch):
    calls=[]
    class Response:
        def raise_for_status(self):pass
        def json(self):return {"data":{"webPages":{"value":[{"name":"博查标题","url":"https://example.com/b","snippet":"摘要","datePublished":"2026-12-25"}]}}}
    class Client:
        def __init__(self,*args,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def post(self,url,**kwargs):calls.append((url,kwargs));return Response()
    monkeypatch.setenv("BOCHA_API_KEY","bocha-key")
    for name in ("TAVILY_API_KEY","SERPER_API_KEY","BING_SEARCH_API_KEY"):monkeypatch.delenv(name,raising=False)
    monkeypatch.setattr(web_tools,"validate_url",lambda value:value)
    monkeypatch.setattr(web_tools.httpx,"Client",Client)
    result=web_tools.search("测试",1,"oneDay")
    assert calls[0][0]=="https://api.bochaai.com/v1/web-search"
    assert calls[0][1]["json"]=={"query":"测试","count":1,"summary":True,"freshness":"oneDay"}
    assert result["results"]==[dict(title="博查标题",url="https://example.com/b",snippet="摘要",source="bocha",published_at="2026-12-25")]


def test_provider_failure_falls_through_to_next_provider(monkeypatch):
    class Response:
        def __init__(self,payload):self.payload=payload
        def raise_for_status(self):pass
        def json(self):return self.payload
    class Client:
        def __init__(self,*args,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def post(self,url,**kwargs):
            if "bochaai" in url:raise RuntimeError("expired key")
            return Response({"results":[{"title":"Tavily 标题","url":"https://example.com/t","snippet":"摘要"}]})
    monkeypatch.setenv("BOCHA_API_KEY","bad")
    monkeypatch.setenv("TAVILY_API_KEY","good")
    monkeypatch.delenv("SERPER_API_KEY",raising=False);monkeypatch.delenv("BING_SEARCH_API_KEY",raising=False)
    monkeypatch.setattr(web_tools,"validate_url",lambda value:value)
    monkeypatch.setattr(web_tools.httpx,"Client",Client)
    result=web_tools.search("测试",1)
    assert result["source"]=="configured_provider" and result["results"][0]["source"]=="tavily"


def test_web_fetch_extracts_plain_text(monkeypatch):
    class Response:
        text='<html><title>标题</title><script>ignore()</script><p>正文内容</p></html>'
        content=text.encode()
        status_code=200
        headers={}
        def raise_for_status(self):pass
    monkeypatch.setattr(web_tools,"_request",lambda *args,**kwargs:("https://example.com",Response()))
    monkeypatch.setattr(web_tools.socket,"getaddrinfo",lambda *args,**kwargs:[(2,1,6,"",("93.184.216.34",443))])
    result=web_tools.fetch("https://example.com")
    assert result["title"]=="标题" and "正文内容" in result["text"] and "ignore" not in result["text"]


@pytest.mark.parametrize("url",["http://127.0.0.1/","http://169.254.169.254/","http://10.0.0.1/"])
def test_web_tools_block_private_addresses(monkeypatch,url):
    monkeypatch.setattr(web_tools.socket,"getaddrinfo",lambda *args,**kwargs:[(2,1,6,"",(url.split('/')[2],80))])
    with pytest.raises(Rule) as error:web_tools.validate_url(url)
    assert error.value.code=="WEB_SSRF"


def test_public_sites_do_not_need_registration_and_business_data_stays_offline(monkeypatch):
    from cloud import https_relay

    monkeypatch.setattr(https_relay.socket, "getaddrinfo",
                        lambda host, port, **kw: [(2,1,6,"",("93.184.216.34",port))])
    for host in ("pypi.org", "files.pythonhosted.org", "mirrors.aliyun.com", "github.com",
                 "independent.example.org", "cdn.other.example.net"):
        assert https_relay.public(host)
    with pytest.raises(Rule) as error:
        project_shell.run(None, dict(command="python a.py", source="ledger", network=True), [])
    assert error.value.code == "TASK_INPUT"
    assert project_shell.packages("pip install httpx") == ["httpx"]


def test_shop_agent_keeps_native_web_and_skill_tools(monkeypatch):
    native={"web_search","web_fetch","run_skill_script"}
    monkeypatch.setattr(shop_agent.acl,"allowed_tools",lambda user:native)
    assert native <= shop_agent.allowed(type("Owner",(),{})())
