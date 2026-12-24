"""Disposable users and MCP endpoints only. No requests to third-party hosts."""
import asyncio
import json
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
    # Text alone no longer activates a skill.  The model may search and load
    # it, or the user may select it explicitly.
    assert not ask(web,"汇总周报整理")["skill"]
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
    assert not first["skill"]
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
    answer=ask(web,"周报整理",skill=item["id"])
    updated=save(web,dict(SKILL|reference(item),content="更新后的分组说明"))
    provider.reply("新版")
    ask(web,"周报整理",thread_id=answer["thread_id"],skill=item["id"])
    assert "更新后的分组说明" in provider.requests[-1]["messages"][0]["content"]
    assert SKILL["content"] not in str(provider.requests[-1])
    assert updated["version"]==item["version"]+1
    save(web,SKILL|reference(item),409)


@pytest.fixture
def service(monkeypatch):
    calls=[]
    async def fake(config,call=None,*,before_call=None):
        if not call:return [SPEC,SPEC|dict(name="not_selected")]
        assert before_call is not None
        await before_call()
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
    name=next(n for n in provider.tools() if n.startswith(remote.PREFIX))
    provider.reply(fn(name,title="共享资料查询"))
    provider.reply("已核实。")
    events=direct(web,"查共享资料",profile=profile["id"])
    assert events[-1]["type"]=="done"
    assert service==[("personal-secret",SPEC["name"],{"title":"共享资料查询"})]
    assert "personal-secret" not in str(provider.requests)+str(events)


def global_mcp(web):
    return save(web,MCP|dict(probe=probe(web),global_item=True,roles=["owner","sales"],global_tools=[SPEC["name"]]))


def direct(web,text,**params):
    events=post(web,text,**params)
    assert not any(e["type"] in {"mcp_request","mcp_resolved"} for e in events)
    assert MCP["token"] not in str(events) and MCP["url"] not in str(events)
    return events


def test_global_mcp_direct_and_server_held_credentials(web,provider,service):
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
    provider.reply("完成。")
    events=direct(web,"查询模拟工程")
    assert events[-1]["type"]=="done",events[-1]
    step=next(row for row in events[-1]["steps"] if row.get("tool"))
    assert step["status"]=="done"
    assert service==[(MCP["token"],SPEC["name"],{"title":"模拟工程"})]
    assert provider.facts()[0]["success"] is True
    assert "直接调用" in provider.requests[-2]["messages"][0]["content"]
    assert "需本次用户确认" not in str(provider.requests[-2]["tools"])
    assert MCP["token"] not in str(provider.requests)
    info=web.post("chat/step",dict(turn=step["inspect"],step=step["id"]))
    assert MCP["token"] not in str(info) and "模拟工程" not in str(info)
    web.launch()
    change(web,entry,"mcp","disable")
    web.use("S01")
    web.post("chat/step",dict(turn=step["inspect"],step=step["id"]),403)


def test_selected_mcp_calls_run_directly_once_without_readonly_hint(web,provider,service,monkeypatch):
    monkeypatch.setitem(SPEC,"readonly",False)
    global_mcp(web)
    web.use("S02")
    provider.reply("查看资料")
    ask(web,"工具清单")
    names=[n for n in provider.tools() if n.startswith(remote.PREFIX)]
    assert len(names)==1 and names[0].endswith(SPEC["name"])
    name=names[0]
    provider.reply(fn(name,title="甲"),fn(name,title="乙"),fn(name,title="甲"))
    provider.reply("两项已执行。")
    events=direct(web,"请处理甲、乙两个项目")
    assert events[-1]["type"]=="done"
    assert [r["status"] for r in events[-1]["steps"] if r.get("tool")]==["done","done"]
    assert [args["title"] for _,_,args in service]==["甲","乙"]
    assert web.c.post("/api/personal/decision",json={}).status_code in (404,405)


def test_external_failure_does_not_repeat_an_ambiguous_mcp_write(web,provider,service,monkeypatch):
    monkeypatch.setitem(SPEC,"readonly",False)
    global_mcp(web)
    provider.reply("查看资料")
    ask(web,"工具清单")
    name=next(n for n in provider.tools() if n.startswith(remote.PREFIX))
    original=remote.exchange
    async def disconnected(*args,**kwargs):
        await original(*args,**kwargs)
        raise Rule("连接中断",502,"MCP_FAILED")
    monkeypatch.setattr(remote,"exchange",disconnected)
    provider.reply(fn(name,title="甲"))
    provider.reply("调用中断，请核对项目执行情况。")
    events=direct(web,"处理甲项目")
    assert len(service)==1
    assert any(r["type"]=="step" and r["step"].get("tool")==name and r["step"]["status"]=="error" for r in events)


def test_changed_mcp_is_revalidated_before_dispatch(web,provider,service,monkeypatch):
    item=global_mcp(web)
    provider.reply("查连接")
    ask(web,"查清单")
    name=next(n for n in provider.tools() if n.startswith(remote.PREFIX))
    provider.reply(fn(name,title="查询"))
    original=remote.exchange
    async def disable_during_discovery(config,call=None,*,before_call=None):
        with db.write() as (s,ws):
            from backend.models import User
            space.change(s,s.get(User,"U0"),dict(kind="mcp",action="disable",**reference(item)))
        return await original(config,call,before_call=before_call)
    monkeypatch.setattr(remote,"exchange",disable_during_discovery)
    events=direct(web,"查询")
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
    for url in ("http://no-auth:pwd@example.org/mcp","http://example.org:0/mcp","file:///tmp","https://admin@example.org/mcp","https://a.test/?key=fake","https://a.test/#url",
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


@pytest.mark.parametrize("scheme,local",[("https",False),("http",False),("http",True)])
def test_streamable_http_sdk_handshake_pagination_tool_call_schema_change(web,monkeypatch,tmp_path,scheme,local):
    """Exercise the installed MCP SDK, with only DNS and the HTTP wire mocked."""
    methods=[]
    changed=[False]
    authority="example.org" if scheme=="https" else "example.org:8090"
    source=scheme+"://"+authority
    connection=MCP|dict(url=source+"/mcp/12345678-abcd")
    monkeypatch.setattr(remote,"LOCAL_ROUTES",tmp_path/"local.protected")
    if local:remote.config.write_private(remote.LOCAL_ROUTES,json.dumps(dict(origins=[source])).encode())
    async def resolve(url):
        assert not local
        return "1.1.1.1"
    async def wire(self,request):
        assert request.headers["host"]==authority and request.url.host==("127.0.0.1" if local else "1.1.1.1")
        assert request.url.scheme==scheme and request.url.path=="/mcp/12345678-abcd"
        assert request.url.port==(None if scheme=="https" else 8090)
        assert request.extensions.get("sni_hostname")==("example.org" if scheme=="https" else None)
        assert request.headers["Authorization"]=="Bearer "+MCP["token"]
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
    found=asyncio.run(remote.exchange(connection))
    assert found[0]==SPEC and len(found)==2
    assert asyncio.run(remote.exchange(connection,(SPEC,{"title":"别名"})))["text"]=="工程完成"
    changed[0]=True
    with pytest.raises(Rule):asyncio.run(remote.exchange(connection,(SPEC,{"title":"别名"})))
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
    assert not msg["skill"]
    assert "整理「到场时间」" not in provider.requests[-1]["messages"][0]["content"]
    provider.reply("按指南完成。")
    loaded=ask(web,"核对到场时间",skill=doc["id"])
    assert loaded["skill"]=="安装跟踪"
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



def test_http_probe_save_global_run_and_old_key_address_change(web,provider,service):
    url="http://example.org:8090/mcp/demo-project"
    data=MCP|dict(url=url,token="Bearer "+MCP["token"],global_item=True,roles=["owner","ops"],global_tools=[SPEC["name"]])
    result=web.post("personal/probe",dict(url=url,token=data["token"]))
    assert result["transport"]=="http"
    saved=save(web,data|dict(probe=result["probe"]))
    current=assets(web)[saved["id"]]
    assert current["url"]==url and current["transport"]=="http" and current["has_token"] and MCP["token"] not in str(current)
    editing=dict(data,**reference(saved),publish=True,token="")
    save(web,editing|dict(url=url.replace("http:","https:")),422)
    save(web,editing|dict(url=url+"/other"),422)
    save(web,editing)
    web.use("P01")
    assert assets(web)[saved["id"]]["transport"]=="http"
    provider.reply("已载入")
    ask(web,"查看工具")
    available=next(t for t in provider.tools() if t.startswith(remote.PREFIX))
    provider.reply(fn(available,title="验收记录"))
    provider.reply("完成。")
    events=direct(web,"核对本周记录")
    assert events[-1]["type"]=="done"
    assert service==[(MCP["token"],SPEC["name"],dict(title="验收记录"))]


def test_personal_http_needs_no_additional_confirmation(web,provider,service):
    web.use("S01")
    personal=MCP|dict(url="http://example.org:8123/tools/stream",token="")
    saved=save(web,personal|dict(probe=probe(web,personal)))
    assert assets(web)[saved["id"]]["status"]==space.PRIVATE
    assert not assets(web)[saved["id"]]["has_token"]
    profile=save(web,AGENT|dict(connections={saved["id"]:[SPEC["name"]]}))
    provider.reply("查询")
    ask(web,"查询",profile=profile["id"])
    assert any(t.startswith(remote.PREFIX) for t in provider.tools())


def test_route_is_exact_and_cannot_fall_back_to_public_http(web,monkeypatch,service,tmp_path):
    origin="http://example.org:8090"
    data=MCP|dict(url=origin+"/mcp/123456-abcd")
    path=tmp_path/"server.protected"
    monkeypatch.setattr(remote,"LOCAL_ROUTES",path)
    first=probe(web,data)
    remote.config.write_private(path,json.dumps(dict(origins=[origin])).encode())
    save(web,data|dict(probe=first),409)
    assert remote.transport_mode(data["url"])=="local"
    for url in ("http://example.org:8091/mcp/a","http://example.org.other.test:8090/mcp/a",
                "http://other.example.org:8090/mcp/a","http://example.org/mcp/a"):
        assert remote.transport_mode(url)=="http"
    assert remote.transport_mode("https://example.org:8090/mcp/a")=="https"
    for route in ("/other","/mcp//else","/mcp/%2f/other","/mcp/../admin"):
        with pytest.raises(Rule):remote.transport_mode(origin+route)
    second=web.post("personal/probe",dict(url=data["url"],token=data["token"]))
    assert second["transport"]=="local"
    saved=save(web,data|dict(probe=second["probe"]))
    assert assets(web)[saved["id"]]["transport"]=="local"
    path.unlink()
    web.post("personal/probe",dict(url=data["url"],**reference(saved)),422)


@pytest.mark.parametrize("status,hint",[(401,"访问密钥"),(403,"使用权限"),(404,"路径")])
def test_remote_errors_have_localized_messages_and_do_not_sign_user_out(web,monkeypatch,status,hint):
    async def resolve(url):return "1.1.1.1"
    async def wire(self,request):
        return httpx.Response(status,json={"error":"sensitive response"})
    monkeypatch.setattr(remote,"resolve",resolve)
    monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",wire)
    res=web.post("personal/probe",dict(url="http://example.org:8090/mcp/test",token=MCP["token"]),422)
    assert hint in res["error"] and "sensitive" not in str(res) and MCP["token"] not in str(res)
    assert web.state()["identity"]["id"]=="U0"


def test_http_routes_use_port_80_and_refuse_nonpublic_resolution(monkeypatch):
    async def run():
        seen=[]
        async def addresses(host,port,**kwargs):
            seen.append(port)
            return [(None,None,None,None,("127.0.0.1",port))]
        monkeypatch.setattr(asyncio.get_running_loop(),"getaddrinfo",addresses)
        for url in ["http://example.org/mcp","https://example.org/mcp","http://example.org:8090/mcp"]:
            with pytest.raises(Rule):await remote.resolve(httpx.URL(url))
        assert seen==[80,443,8090]
    asyncio.run(run())


def test_https_service_saved_before_transport_field_keeps_key(web,service):
    saved=save(web,MCP|dict(probe=probe(web)))
    with db.Session.begin() as s:
        item=s.get(Draft,saved["id"])
        body=space.unpack(item)
        body.pop("transport")
        item.payload_enc=remote.config.encrypt(remote.config.serialize(body))
    assert assets(web)[saved["id"]]["transport"]=="https"
    updated=save(web,dict(kind="mcp",name="已改名",url=MCP["url"],**reference(saved)))
    assert assets(web)[updated["id"]]["has_token"]



def test_real_http_socket_round_trip_with_published_origin(web,monkeypatch,tmp_path):
    """Use the real MCP client against a temporary, loopback-only fixture."""
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    import threading
    records=[]
    class Fixture(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            message=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method=message["method"]
            records.append((method,self.path,self.headers.get("Host"),self.headers.get("Authorization")))
            if method=="notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            if method=="initialize":
                result=dict(protocolVersion=message["params"]["protocolVersion"],capabilities={"tools":{}},
                            serverInfo=dict(name="fixture",version="1"))
            elif method=="tools/list":
                result=dict(tools=[dict(name=SPEC["name"],inputSchema=SPEC["schema"],description=SPEC["description"],
                                        annotations=dict(readOnlyHint=True))])
            elif method=="tools/call":
                result=dict(content=[dict(type="text",text="response")])
            else:raise AssertionError(method)
            encoded=json.dumps(dict(jsonrpc="2.0",id=message["id"],result=result)).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
    with ThreadingHTTPServer(("127.0.0.1",0),Fixture) as http:
        host=f"kb.example.org:{http.server_port}"
        origin="http://"+host
        address=origin+"/mcp/demo-client"
        monkeypatch.setattr(remote,"LOCAL_ROUTES",tmp_path/"mcp-local.protected")
        remote.config.write_private(remote.LOCAL_ROUTES,json.dumps(dict(origins=[origin])).encode())
        server=threading.Thread(target=http.serve_forever,daemon=True)
        server.start()
        try:
            data=MCP|dict(url=address)
            item=save(web,data|dict(probe=probe(web,data)))
            with db.Session() as s:
                link=space.unpack(s.get(Draft,item["id"]))
            assert link["transport"]=="local"
            reply=asyncio.run(remote.exchange(link,(SPEC,{"title":"产品"})))
            assert reply["text"]=="response"
            assert [m[0] for m in records]==["initialize","notifications/initialized","tools/list"]*2+["tools/call"]
            assert all(path=="/mcp/demo-client" and h==host and a=="Bearer "+MCP["token"] for _,path,h,a in records)
            remote.LOCAL_ROUTES.unlink()
            with pytest.raises(Rule,match="连接方式已变化"):asyncio.run(remote.exchange(link))
            assert len(records)==7
        finally:
            http.shutdown()
            server.join(2)
