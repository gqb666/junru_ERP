"""Exercise the client SDK on an in-process SSE wire and isolated account fixtures."""
import asyncio
import json

import httpx
import pytest

from backend import agent_space, mcp_import, remote_mcp
from backend.core import Rule
from test_agent import ask, provider
from test_agent_space import MCP, SPEC, assets, reference, save, service


@pytest.mark.parametrize("headers",[
    {"Authorization":"Bearer "}, {"Authorization":"not a bearer"},
    {"Host":"different.example"}, {"X-Test":"bad\r\nvalue"}, {"X-Test":"one","x-test":"two"},
])
def test_invalid_headers_rejected_at_import_and_connection(headers):
    item=dict(url="https://example.org/mcp",headers=headers)
    with pytest.raises(Rule):
        mcp_import.parse({"mcpServers":{"test":item}})
    with pytest.raises(Rule):
        agent_space.connection(item,None)


def test_import_two_servers_scope_headers_and_tool_visibility(web,service,provider):
    doc={"mcpServers":{
        "甲":{"url":"https://example.org/mcp"},
        "乙":{"serverUrl":"https://example.org/sse","type":"sse",
             "headers":{"Authorization":"Bearer fixture","X-Workspace":"dept77","X-API-Key":"demo-api-key"}}}}
    one,two=web.post("personal/import-mcp",{"json":doc})["items"]
    assert one["transport"]=="https" and two["transport"]=="sse"
    config=dict(url=two["url"],protocol=two["transport"],token=two["token"],headers=two["headers"])
    info=web.post("personal/probe",config)
    assert info["duration_ms"]>=0 and "demo-api-key" not in str(info)
    form=MCP | config | dict(probe=info["probe"],enabled_tools=[SPEC["name"]])
    save(web, form | dict(headers={"X-Workspace":"different"}),409)
    created=save(web,form)
    asset=assets(web)[created["id"]]
    assert asset["protocol"]=="sse" and asset["header_names"]==["X-API-Key","X-Workspace"]
    assert "demo-api-key" not in str(web.state()) and "dept77" not in str(asset)
    provider.reply("查询工具。")
    ask(web,"查看工具")
    names=[t for t in provider.tools() if t.startswith(remote_mcp.PREFIX)]
    assert len(names)==1 and names[0].endswith(SPEC["name"])
    assert "demo-api-key" not in str(provider.requests)
    save(web, dict(kind="mcp",name=MCP["name"],url=config["url"],enabled_tools=[],**reference(created)))
    provider.reply("已关闭。")
    ask(web,"查看工具")
    assert not any(t.startswith(remote_mcp.PREFIX) for t in provider.tools())


def test_sse_sdk_lists_and_invokes_only_after_verifying_scope(monkeypatch):
    async def exercise():
        replies=asyncio.Queue()
        seen=[]
        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"event: endpoint\ndata: /messages?session_id=test-local\n\n"
                while True:
                    yield await replies.get()
        async def wire(self,request):
            assert request.headers["host"]=="example.org"
            assert request.headers["X-Workspace"]=="north"
            assert request.headers["X-Api-Key"]=="sample-header"
            assert request.url.host=="1.1.1.1"
            if request.method=="GET":
                assert request.url.path=="/sse"
                return httpx.Response(200,headers={"content-type":"text/event-stream"},stream=Stream())
            assert request.method=="POST" and request.url.path=="/messages"
            msg=json.loads(await request.aread())
            method=msg["method"]
            seen.append(method)
            if method=="initialize":
                result=dict(protocolVersion=msg["params"]["protocolVersion"],capabilities={"tools":{}},
                            serverInfo=dict(name="test",version="1"))
            elif method=="tools/list":
                result=dict(tools=[dict(name=SPEC["name"],description=SPEC["description"],
                                       inputSchema=SPEC["schema"],annotations=dict(readOnlyHint=True))])
            elif method=="tools/call":
                assert "verified" in seen
                result=dict(content=[dict(type="text",text="ok sample-header")],isError=False)
            else:
                return httpx.Response(202)
            answer=json.dumps(dict(jsonrpc="2.0",id=msg["id"],result=result))
            replies.put_nowait(f"event: message\ndata: {answer}\n\n".encode())
            return httpx.Response(202)
        async def resolve(url):
            return "1.1.1.1"
        async def verify():
            seen.append("verified")
        monkeypatch.setattr(remote_mcp,"resolve",resolve)
        monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",wire)
        connection=dict(url="https://example.org/sse",name="测试",protocol="sse",
                        headers={"X-Workspace":"north","X-Api-Key":"sample-header"})
        async with asyncio.timeout(5):
            result=await remote_mcp.exchange(connection,(SPEC,{"title":"样例"}),before_call=verify)
        assert "sample-header" not in result["text"] and "ok" in result["text"]
        assert seen.count("tools/call")==1 and seen.count("tools/list")==1
    asyncio.run(exercise())
