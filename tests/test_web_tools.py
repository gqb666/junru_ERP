import pytest
from backend import web_tools
from backend import project_shell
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


def test_project_shell_whitelist_keeps_business_data_offline():
    assert {"pypi.org","files.pythonhosted.org","mirrors.aliyun.com","github.com"} <= set(project_shell.DOCS)
    assert project_shell.packages("pip install httpx") == ["httpx"]
