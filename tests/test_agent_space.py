"""Disposable users and MCP endpoints only. No requests to third-party hosts."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
import time
import httpx
import pytest
from backend import agent_space as space,remote_mcp as remote,db
from backend.models import Draft
from backend.core import Rule
from test_agent import ask,fn,provider,post
from test_shop_agent import shop
from test_commerce import platform
from test_store_analytics import allow3

SKILL=dict(kind="skill",name="周报整理",channel="chat",auto=True,content="对「周报整理」分组展示项目进度。")
AGENT=dict(kind="agent",name="项目助手",channel="chat",content="只总结项目进度。")
MCP=dict(kind="mcp",name="项目资料",url="https://example.org/mcp",token="synthetic-do-not-return")
SPEC=dict(name="query_project",schema={"type":"object","properties":{"title":{"type":"string"}},
          "required":["title"],"additionalProperties":False},readonly=True,description="核对项目进度")


def save(web,form,status=200):
    return web.cmd("personal_save",expect=status,**form)


def change(web,item,kind,operation,status=200):
    return web.post("command",dict(action="personal_change",key=space.uid(),data=dict(kind=kind,action=operation,
                    id=item["id"],version=item["version"])),status)


def assets(web):
    return {i["id"]:i for i in web.state()["personal"]}


def reference(item):
    return dict(id=item["id"],version=item["version"])


def test_employee_skill_share_use_unshare_no_cross_owner_edits(web,provider):
    web.use("S01")
    assert "skill_create" not in web.state()["assistant_rights"]
    item=save(web,SKILL)
    key=item["id"]
    assert assets(web)[key]["status"]==space.PRIVATE
    provider.reply("准时完成。")
    assert ask(web,"汇总周报整理")["skill"]==SKILL["name"]
    web.use("S02")
    assert key not in assets(web)
    save(web,SKILL|reference(item),403)
    post(web,skill=key,status=403)
    change(web,item,"skill","delete",403)
    web.use("S01")
    shared=change(web,item,"skill","share")
    change(web,item,"skill","delete",409)
    save(web,SKILL|reference(shared),409)
    web.use("S02")
    assert not assets(web)[key]["mine"]
    save(web,SKILL|reference(shared)|dict(publish=True),403)
    provider.reply("其他成员可主动选择。")
    assert ask(web,"处理",skill=key)["skill"]==SKILL["name"]
    provider.reply("不会自动加载其他成员的内容。")
    assert not ask(web,"周报整理")["skill"]
    copied=save(web,SKILL)
    web.use("S01")
    active=change(web,shared,"skill","unshare")
    deleted=change(web,active,"skill","delete")
    post(web,skill=key,status=403)
    change(web,deleted,"skill","restore")
    assert assets(web)[key]["status"]==space.PRIVATE
    web.use("S02")
    assert key not in assets(web) and copied["id"] in assets(web)


def test_global_role_assignment_and_runtime_isolation(web,provider,platform):
    allow3(web)
    global_skill=SKILL|dict(global_item=True,roles=["owner","ops"],channel="agent1688",content="今天只核对「进店搜索词」。")
    key=save(web,global_skill)
    assistant=AGENT|dict(global_item=True,roles=["owner","ops"],channel="agent1688",skills=[key["id"]])
    agent=save(web,assistant)
    save(web,assistant|dict(name="错误分配",roles=["sales"]),403)
    web.use("S01")
    assert not assets(web)
    save(web,SKILL|dict(global_item=True,roles=["sales"]),403)
    web.use("B01")
    assert not assets(web)
    shop(web,"查询",profile=agent["id"],status=403)
    web.use("P01")
    assert len(assets(web))==2
    save(web,global_skill|reference(key)|dict(publish=True),403)
    post(web,"企业台账",profile=agent["id"],status=403)
    provider.reply("已核对")
    first=shop(web,"看进店搜索词",profile=agent["id"])
    assert first["skill"]==global_skill["name"]
    system=provider.requests[-1]["messages"][0]["content"]
    assert assistant["content"] in system and system.count(global_skill["content"])==1
    assert not web.c.get("/api/chat/1688/history").json()["threads"]
    assert web.c.get("/api/chat/1688/history?profile="+agent["id"]).json()["threads"][0]["id"]==first["thread_id"]
    shop(web,"换默认",thread_id=first["thread_id"],status=403)
    web.launch()
    change(web,key,"skill","disable")
    web.use("P01")
    shop(web,"继续",profile=agent["id"],thread_id=first["thread_id"],status=403)


def test_agent_references_only_assigned_skills_and_cannot_implicitly_publish_private_text(web,provider):
    web.use("S01")
    rule=save(web,SKILL)
    data=AGENT|dict(skills=[rule["id"]])
    agent=save(web,data)
    change(web,agent,"agent","share",409)
    change(web,rule,"skill","share")
    shared=change(web,agent,"agent","share")
    web.use("S02")
    provider.reply("完成。")
    first=ask(web,"概括进度",profile=agent["id"])
    assert SKILL["content"] in provider.requests[-1]["messages"][0]["content"]
    web.use("S01")
    change(web,shared,"agent","disable")
    web.use("S02")
    post(web,"继续",profile=agent["id"],thread_id=first["thread_id"],status=403)
    assert not web.c.get("/api/chat/history").json()["threads"]


def test_editing_text_in_place_no_stale_lookup_or_business_history_loss(web,provider):
    item=save(web,SKILL)
    provider.reply("初版")
    answer=ask(web,"周报整理")
    updated=save(web,dict(SKILL|reference(item),content="更新后的分组说明"))
    provider.reply("新版")
    ask(web,"周报整理",thread_id=answer["thread_id"])
    assert "更新后的分组说明" in provider.requests[-1]["messages"][0]["content"]
    assert SKILL["content"] not in str(provider.requests[-1])
    assert updated["version"]==item["version"]+1
    save(web,SKILL|reference(item),409)


@pytest.fixture
def service(monkeypatch):
    calls=[]
    async def fake(config,call=None):
        if not call:return [SPEC,SPEC|dict(name="not_selected")]
        spec,args=call
        calls.append((config["token"],spec["name"],args))
        return dict(text="模拟工程已发货。",source=config["name"],method=spec["name"],truncated=False)
    monkeypatch.setattr(remote,"exchange",fake)
    return calls


def probe(web,mcp=MCP):
    res=web.post("personal/probe",{k:mcp[k] for k in ("url","token")})
    assert res["tools"][0]["name"]==SPEC["name"] and MCP["token"] not in str(res)
    return res["probe"]


def test_probe_is_actor_and_endpoint_bound_personal_shares_never_use_anothers_bearer(web,provider,service):
    web.use("S01")
    ticket=probe(web)
    save(web,MCP,409)
    save(web,MCP|dict(probe=ticket,url="https://example.com/different"),409)
    save(web,MCP|dict(probe=ticket,token="changed"),409)
    conn=save(web,MCP|dict(probe=ticket))
    assert MCP["token"] not in str(web.state())
    share=change(web,conn,"mcp","share")
    profile=save(web,AGENT|dict(connections={conn["id"]:[SPEC["name"]]}))
    change(web,profile,"agent","share")
    web.use("S02")
    save(web,MCP|dict(probe=ticket),409)
    assert MCP["token"] not in str(web.state())
    post(web,"进度",profile=profile["id"],status=403)
    own=MCP|dict(token="personal-secret")
    save(web,own|dict(probe=probe(web,own),source=share["id"]))
    provider.reply("已开始")
    ask(web,"看看",profile=profile["id"])
    assert len([n for n in provider.tools() if n.startswith(remote.PREFIX)])==1
    assert MCP["token"] not in str(provider.requests)
    assert not service


def global_mcp(web):
    return save(web,MCP|dict(probe=probe(web),global_item=True,roles=["owner","sales"],global_tools=[SPEC["name"]]))


def wait_for_mcp(web,text,answer,before=None):
    with ThreadPoolExecutor(max_workers=1) as pool:
        task=pool.submit(post,web,text)
        for _ in range(150):
            if remote.PENDING or task.done():break
            time.sleep(.02)
        if task.done():raise AssertionError(str(task.result())[-300:])
        ticket=next(iter(remote.PENDING))
        try:
            if before:before(ticket)
        finally:web.post("personal/decision",dict(key=ticket,allow=answer))
        events=task.result(timeout=10)
        web.post("personal/decision",dict(key=ticket,allow=True),404)
        assert not remote.PENDING and MCP["token"] not in str(events)
        assert any(x["type"]=="mcp_request" for x in events)
        return events


@pytest.mark.parametrize("allow",[True,False])
def test_global_mcp_consent_and_server_held_credentials(web,provider,service,allow):
    start=web.state()
    entry=global_mcp(web)
    assert not start["personal"]
    web.use("F01")
    assert not assets(web)
    provider.reply("财务没有这项工具")
    ask(web,"查项目")
    assert not any(n.startswith(remote.PREFIX) for n in provider.tools())
    web.use("S01")
    shared=assets(web)[entry["id"]]
    assert "token" not in shared and "url" not in shared and not shared["mine"]
    assert [t["name"] for t in shared["tools"]]==[SPEC["name"]]
    provider.reply("收到")
    ask(web,"检查清单")
    names=[n for n in provider.tools() if n.startswith(remote.PREFIX)]
    assert len(names)==1
    provider.reply(fn(names[0],title="模拟工程"))
    provider.reply("完成。" if allow else "已取消。")
    def before(ticket):
        assert not service
        with pytest.raises(Rule):remote.decide("U0",ticket,True)
    events=wait_for_mcp(web,"查询模拟工程",allow,before)
    assert events[-1]["type"]=="done",events[-1]
    step=next(row for row in events[-1]["steps"] if row.get("tool"))
    assert step["status"]==("done" if allow else "error")
    assert not service if not allow else service==[(MCP["token"],SPEC["name"],{"title":"模拟工程"})]
    assert provider.facts()[0]["success"] is allow
    assert MCP["token"] not in str(provider.requests)
    info=web.post("chat/step",dict(turn=step["inspect"],step=step["id"]))
    assert MCP["token"] not in str(info) and "模拟工程" not in str(info)
    web.launch()
    change(web,entry,"mcp","disable")
    web.use("S01")
    web.post("chat/step",dict(turn=step["inspect"],step=step["id"]),403)


def test_changed_mcp_is_revalidated_before_dispatch(web,provider,service):
    item=global_mcp(web)
    provider.reply("查连接")
    ask(web,"查清单")
    name=next(n for n in provider.tools() if n.startswith(remote.PREFIX))
    provider.reply(fn(name,title="查询"))
    events=wait_for_mcp(web,"查询",True,lambda _:change(web,item,"mcp","disable"))
    assert not service and events[-1]["type"]=="error"


def test_mcp_private_auto_binding_never_leaks_credential(web,provider,service):
    item=global_mcp(web)
    assert MCP["token"] not in str(web.state())
    with db.Session() as s:
        doc=s.get(Draft,item["id"])
        assert MCP["token"] not in doc.payload_enc and MCP["token"] not in str(doc.result)
    update=MCP|reference(item)|dict(publish=True,token="",global_item=True,roles=["sales"],global_tools=["query_project"])
    save(web,update|dict(url="https://example.net/mcp"),422)
    save(web,update|dict(global_tools=["not_available"]),422)
    updated=save(web,update)
    deleted=change(web,updated,"mcp","delete")
    restored=change(web,deleted,"mcp","restore")
    assert assets(web)[item["id"]]["status"]==space.PAUSED
    change(web,restored,"mcp","enable")
    provider.reply("本角色没有全局连接")
    ask(web,"测试")
    assert not any(t.startswith(remote.PREFIX) for t in provider.tools())


def test_connection_check_rejects_non_public_or_redirected_endpoints(web,monkeypatch):
    for url in ("http://example.org/mcp","file:///tmp","https://admin@example.org/mcp","https://a.test/?key=fake","https://a.test/#url",
                "https://a.test:0/mcp","https://a.test:70000","https://a.test\\private/mcp"):
        web.post("personal/probe",dict(url=url),422)
    for addr in ("127.0.0.1","10.0.0.1","192.168.0.1","169.254.169.254","0.0.0.0","224.0.0.1","::1","::","fc00::1","::ffff:127.0.0.1","64:ff9b::a00:1"):
        assert not remote.public_address(addr)
    assert remote.public_address("8.8.8.8")
    async def run():
        async def addresses(*a,**kw):return [(None,None,None,None,("1.1.1.1",0)),(None,None,None,None,("192.168.2.2",0))]
        monkeypatch.setattr(asyncio.get_running_loop(),"getaddrinfo",addresses)
        with pytest.raises(Rule):await remote.resolve(httpx.URL("https://docs.example.org"))
        async def redirect(self,request):
            return httpx.Response(302,headers={"location":"https://other.example.org/"})
        monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",redirect)
        url=httpx.URL(MCP["url"])
        trans=remote.BoundTransport(url,"1.1.1.1")
        with pytest.raises(Rule):await trans.handle_async_request(httpx.Request("POST",url))
        with pytest.raises(Rule):await trans.handle_async_request(httpx.Request("POST","https://redirect.example.org"))
        await trans.aclose()
    asyncio.run(run())


def test_streamable_http_sdk_handshake_pagination_tool_call_schema_change(web,monkeypatch):
    """Exercise the installed MCP SDK, with only DNS and the HTTP wire mocked."""
    methods=[]
    changed=[False]
    async def resolve(url):return "1.1.1.1"
    async def wire(self,request):
        assert request.headers["host"]=="example.org" and request.url.host=="1.1.1.1"
        assert request.extensions["sni_hostname"]=="example.org" and request.headers["Authorization"]=="Bearer "+MCP["token"]
        req=json.loads(await request.aread())
        method=req["method"]
        methods.append(method)
        if method=="initialize":
            result=dict(protocolVersion=req["params"]["protocolVersion"],capabilities={"tools":{}},serverInfo=dict(name="demo",version="1"))
        elif method=="notifications/initialized":return httpx.Response(202)
        elif method=="tools/list":
            if (req.get("params") or {}).get("cursor"):
                result=dict(tools=[dict(name="status",inputSchema=dict(type="object",properties={}))])
            else:
                result=dict(tools=[dict(name=SPEC["name"],description="changed" if changed[0] else SPEC["description"],
                                       inputSchema=SPEC["schema"],annotations=dict(readOnlyHint=True))],nextCursor="second")
        elif method=="tools/call":
            assert req["params"]["name"]==SPEC["name"]
            result=dict(content=[dict(type="text",text="工程完成")],isError=False)
        else:raise AssertionError(method)
        return httpx.Response(200,json=dict(jsonrpc="2.0",id=req["id"],result=result))
    monkeypatch.setattr(remote,"resolve",resolve)
    monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",wire)
    found=asyncio.run(remote.exchange(MCP))
    assert found[0]==SPEC and len(found)==2
    assert asyncio.run(remote.exchange(MCP,(SPEC,{"title":"别名"})))["text"]=="工程完成"
    changed[0]=True
    with pytest.raises(Rule):asyncio.run(remote.exchange(MCP,(SPEC,{"title":"别名"})))
    assert methods.count("initialize")==3 and methods.count("tools/call")==1


def test_system_admin_global_setup_separate_from_execution_and_ownership(web,provider,platform):
    from backend.models import User,uid
    allow3(web)
    who=web.cmd("user",name="配置管理员",username="workspace-config",team="系统组",role="admin",
                department_id="management",password=uid())["id"]
    private=save(web,SKILL)
    with db.Session.begin()as s:s.get(User,who).must_change=False
    web.use(who)
    assert not assets(web)
    save(web,SKILL|reference(private),403)
    item=save(web,SKILL|dict(global_item=True,channel="agent1688",roles=["ops"]))
    agent=save(web,AGENT|dict(global_item=True,channel="agent1688",roles=["ops"],skills=[item["id"]]))
    state=web.state()
    assert "shop_chat" not in state["assistant_rights"] and not state["inquiries"] and not state["orders"]
    assert len(state["personal"])==2 and all(not row["included"] for row in state["personal"])
    shop(web,"查询",profile=agent["id"],status=403)
    web.use("P01")
    provider.reply("已核对。")
    assert shop(web,"按要求检查",profile=agent["id"])["type"]=="done"
    assert SKILL["content"] in provider.requests[-1]["messages"][0]["content"]
    web.launch()
    assert assets(web)[item["id"]]["mine"]
    change(web,item,"skill","disable")
    web.use("P01")
    shop(web,"按要求检查",profile=agent["id"],status=403)


def test_plain_text_skill_import_auto_no_repeated_form_or_hooks(web,provider):
    web.use("S01")
    doc=save(web,dict(kind="skill",markdown="---\nname: 安装跟踪\ndescription: 售后记录\nchannel: chat\nauto: true\n---\n整理「到场时间」及待办。"))
    provider.reply("已整理。")
    msg=ask(web,"核对到场时间")
    assert msg["skill"]=="安装跟踪"
    assert "整理「到场时间」" in provider.requests[-1]["messages"][0]["content"]
    assert assets(web)[doc["id"]]["auto"] is True
    save(web,dict(kind="skill",markdown="---\nname: 测试\nauto: true\ncommand: example\n---\n无"),422)
    save(web,dict(kind="agent",name="测试",channel="chat",content="内容",connections={"made-up":["test"]}),403)
    assert not web.state()["drafts"]


def test_shared_mcp_cannot_reuse_global_template_or_add_undeclared_tools(web,provider,service):
    item=global_mcp(web)
    web.use("S02")
    state=assets(web)
    assert set(t["name"] for t in state[item["id"]]["tools"])=={"query_project"}
    save(web,AGENT|dict(connections={item["id"]:["not_selected"]}),403)
    save(web,MCP|dict(probe=probe(web),global_item=True,roles=["sales"],global_tools=[SPEC["name"]]),403)
    web.launch()
    change(web,item,"mcp","unshare",403)


def test_archived_data_survives_profile_change_but_cannot_cross_threads(web,provider):
    first=save(web,AGENT)
    second=save(web,AGENT|dict(name="其他助手"))
    provider.reply("这是原会话。")
    msg=ask(web,"整理",profile=first["id"])
    post(web,"跟进",thread_id=msg["thread_id"],profile=second["id"],status=403)
    post(web,"跟进",thread_id=msg["thread_id"],status=403)
    updated=save(web,AGENT|reference(first)|dict(content="新说明"))
    provider.reply("已继续。")
    ask(web,"继续",thread_id=msg["thread_id"],profile=first["id"])
    assert "新说明" in provider.requests[-1]["messages"][0]["content"]
    assert "这是原会话" in str(provider.requests[-1])
    removed=change(web,updated,"agent","delete")
    assert web.c.get("/api/chat/history?profile="+first["id"]).status_code==403
    change(web,removed,"agent","restore")
    assert len(web.c.get("/api/chat/history?profile="+first["id"]).json()["threads"][0]["messages"])==2
