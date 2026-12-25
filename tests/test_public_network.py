"""Public network routing with fake DNS, HTTP responses and a loopback gateway."""
from contextlib import contextmanager
import socket
from threading import Thread
from urllib.parse import urlsplit

import httpx
import pytest

from backend import web_tools
from backend.core import Rule
from cloud import https_relay
from test_agent import ask, fn, provider


def records(*addresses, port=443):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
            for ip in addresses]


@pytest.mark.parametrize("bad", [
    "127.0.0.1", "10.0.0.5", "100.64.0.1", "172.16.0.10", "192.168.1.10", "169.254.169.254",
    "198.18.0.5", "224.0.0.1", "0.0.0.0", "::1", "::", "fd00::1", "fe80::1", "::ffff:127.0.0.1",
])
def test_both_transports_reject_mixed_dns_and_private_ips(monkeypatch, bad):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: records("93.184.216.34", bad))
    with pytest.raises(ValueError):
        https_relay.public("docs.example.net", 8181)
    with pytest.raises(Rule) as error:
        web_tools.validate_url("http://docs.example.net:8181/v1")
    assert error.value.code == "WEB_SSRF"


def test_public_results_fall_back_after_timeout_and_empty_challenge(monkeypatch):
    urls = []
    monkeypatch.setattr(web_tools, "_provider", lambda *args: None)

    def request(url, **kwargs):
        urls.append(urlsplit(url).hostname)
        if len(urls) == 1:
            raise httpx.ConnectTimeout("unreachable")
        return url, httpx.Response(200, text='<a class="result__a" href="https://example.org/a">资料</a>')

    monkeypatch.setattr(web_tools, "_request", request)
    assert web_tools.run("web_search", {"query": "资料"})["results"][0]["source"] == "duckduckgo"
    assert urls == ["cn.bing.com", "html.duckduckgo.com"]
    monkeypatch.setattr(web_tools, "_request", lambda *a, **kw: ("", httpx.Response(200, text="<html>验证码</html>")))
    with pytest.raises(Rule) as failure:
        web_tools.run("web_search", {"query": "资料"})
    assert failure.value.code == "WEB_UNAVAILABLE"


def test_rss_search_fetches_clean_sources_and_never_sends_keys(monkeypatch):
    calls = []
    rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss><channel>
      <item><title>无效</title><link>https://user@example.com</link></item>
      <item><title>资料 A</title><link>https://unlisted.example.org:8443/report</link>
      <pubDate>2026-12-01</pubDate><description>示例 &amp; 内容</description></item>
      <item><title>资料 B</title><link>https://b.example.org</link></item>
    </channel></rss>"""

    def request(url, **kwargs):
        calls.append((url, kwargs))
        return url, httpx.Response(200, text=rss)

    monkeypatch.setattr(web_tools, "_provider", lambda *args: None)
    monkeypatch.setattr(web_tools, "_request", request)
    result = web_tools.run("web_search", {"query": " 公开资料 ", "count": 1})
    assert len(calls) == 1
    assert calls[0][1]["params"] == {"format": "rss", "q": "公开资料"}
    assert not calls[0][1].get("headers")
    assert result["results"] == [dict(source="bing_rss", title="资料 A", published_at="2026-12-01",
                                      url="https://unlisted.example.org:8443/report", snippet="示例 & 内容")]
    assert web_tools._bing_rss("<rss><channel/></rss>") == []
    assert web_tools._bing_rss("<!DOCTYPE html><rss><channel/></rss>") is None


def test_exhausted_search_does_not_repeat_all_engines(web, provider, monkeypatch):
    calls = []

    def unavailable(url, **options):
        calls.append(url)
        raise httpx.ConnectTimeout("unavailable")

    monkeypatch.setattr(web_tools, "_provider", lambda *a: None)
    monkeypatch.setattr(web_tools, "_request", unavailable)
    provider.reply(fn("web_search", query="文档"))
    provider.reply("搜索失败。")
    ask(web, "查看外网文档")
    assert len(calls) == len(set(calls)) == 2
    assert provider.facts()[0]["error_code"] == "WEB_UNAVAILABLE"


def simulate(monkeypatch, dns, handler):
    client = httpx.Client
    monkeypatch.setattr(socket, "getaddrinfo", dns)
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))


def test_fetch_pins_tls_and_rechecks_cross_domain_redirect(monkeypatch):
    calls, lookups = [], []

    def dns(host, port, **kwargs):
        lookups.append((host, port))
        ip = "93.184.216.34" if host == "manual.example.org" else "93.184.216.35"
        return records(ip, port=port)

    def handler(request):
        calls.append((request.url.host, request.headers["Host"], request.extensions["sni_hostname"]))
        assert not {"authorization", "cookie"} & request.headers.keys()
        if len(calls) == 1:
            return httpx.Response(302, headers={"location": "https://cdn.example.com:10443/a",
                                                "set-cookie": "ignore=123"})
        return httpx.Response(200, text="<title>手册</title><p>资料</p>")

    simulate(monkeypatch, dns, handler)
    data = web_tools.fetch("https://manual.example.org:8443")
    assert data["url"] == "https://cdn.example.com:10443/a" and data["title"] == "手册"
    assert lookups == [("manual.example.org", 8443), ("cdn.example.com", 10443)]
    assert calls == [("93.184.216.34", "manual.example.org:8443", "manual.example.org"),
                     ("93.184.216.35", "cdn.example.com:10443", "cdn.example.com")]


def test_redirect_to_internal_service_fails_before_second_request(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(302, headers={"location": "http://private.example.org:8080/"})

    def dns(host, port, **kwargs):
        return records("127.0.0.1" if host.startswith("private.") else "93.184.216.34", port=port)

    simulate(monkeypatch, dns, handler)
    with pytest.raises(Rule) as blocked:
        web_tools.fetch("https://public.example.org")
    assert blocked.value.code == "WEB_SSRF"
    assert calls == ["93.184.216.34"]


@contextmanager
def relay():
    with https_relay.Local(("127.0.0.1", 0), https_relay.Forward) as proxy:
        worker = Thread(target=proxy.serve_forever, kwargs={"poll_interval": .03}, daemon=True)
        worker.start()
        try:
            with socket.create_connection(proxy.server_address, timeout=3) as client:
                yield client
        finally:
            proxy.shutdown()
            worker.join(3)


@pytest.mark.parametrize("secure", [False, True])
def test_shell_gateway_forwards_arbitrary_public_domains_and_ports(monkeypatch, secure):
    endpoint, fake_server = socket.socketpair()
    fake_server.settimeout(3)
    calls = []

    def dial(host, port):
        calls.append((host, port))
        return endpoint

    monkeypatch.setattr(https_relay, "dial", dial)
    with fake_server, relay() as client:
        if secure:
            client.sendall(b"CONNECT other.example.org:9443 HTTP/1.1\r\n\r\ntest")
            assert client.recv(512).startswith(b"HTTP/1.1 200 Connection Established")
            assert fake_server.recv(128) == b"test"
            assert calls == [("other.example.org", 9443)]
        else:
            client.sendall(b"POST http://public.example.net:8081/a?x=1 HTTP/1.1\r\n"
                           b"Host: elsewhere.invalid\r\nProxy-Authorization: token\r\n"
                           b"Content-Length: 4\r\n\r\ntest")
            reply = b""
            while not reply.endswith(b"test"):
                part = fake_server.recv(1024)
                assert part, "gateway closed before forwarding the request body"
                reply += part
            assert reply.startswith(b"POST /a?x=1 HTTP/1.1\r\nHost: public.example.net:8081\r\n")
            assert b"token" not in reply and b"elsewhere" not in reply
            assert calls == [("public.example.net", 8081)]
        fake_server.sendall(b"response")
        assert client.recv(300) == b"response"
        fake_server.close()


@pytest.mark.parametrize("request_head", [
    b"CONNECT bad:443 HTTP/1.1", b"GET file:///etc/file HTTP/1.1",
    b"CONNECT public.example.org:0 HTTP/1.1", b"GET http://user@example.net/ HTTP/1.1",
    b"CONNECT public.example.org:77777 HTTP/1.1",
])
def test_malformed_proxy_requests_are_not_forwarded(request_head):
    with pytest.raises(ValueError):
        https_relay.destination(request_head)
