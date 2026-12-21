"""Exercise role and member assistant grants against the disposable workspace in conftest."""
from backend.models import uid
from test_identity import agent

FIELDS = dict(name="月报演示",description="模拟目标差额",content="先列目标，再列完成率。",tools=["sales_summary"])


def grant(web,roles=None,users=None):
    """Send complete role rows and replace only the given members' sparse overrides."""
    p=web.state()["assistant_policy"]
    rows={role:p["roles"][role]|changes for role,changes in (roles or {}).items()}
    web.cmd("assistant_policy",version=p["version"],roles=rows,users=users or {})


def skills(web):
    return {row["id"]:row for row in web.state()["skills"]}


def advance(web,action,item,**data):
    return web.cmd(action,id=item["id"],version=item["version"],**data)


def test_grant_editor_validation_versions_and_original_table_scope(web):
    start=web.state()
    p=start["assistant_policy"]
    assert p["roles"]==p["defaults"]
    assert p["limits"]["sales"]["cash"]
    for invalid in ({"S01":{"skill_delete":1}},{"S01":{"bad":True}},{"S01":{"chat":"true"}}):
        web.cmd("assistant_policy",version=p["version"],users=invalid,expect=422)
    web.cmd("assistant_policy",version=p["version"],roles={"sales":{"query":True}},expect=422)
    web.cmd("assistant_policy",version=p["version"],users={"missing":{"chat":False}},expect=403)
    assert web.state()["assistant_policy"]==p
    grant(web,roles={"sales":{"chat":False,"skill_create":True}},
          users={"S01":{"chat":True,"skill_delete":True,"cash":True}})
    web.cmd("assistant_policy",version=p["version"],users={"S01":{}},expect=409)
    after=web.state()
    assert after["permissions"]==start["permissions"]
    assert any(a["target"]=="S01.skill_delete" and a["event"]=="修改助手权限" for a in after["audit"])
    web.use("S01")
    d=web.state()
    assert "assistant_policy" not in d and "assistants" not in d["workspace"]
    assert {"query","chat","skill_create","skill_delete"}<=set(d["assistant_rights"])
    assert "cash" not in skills(web) and not d["payments"]
    web.cmd("assistant_policy",version=p["version"]+1,users={"S01":{}},expect=403)
    web.cmd("skill_create",**(FIELDS|{"tools":["cash_summary"]}),expect=403)
    web.use("S02")
    other=web.state()["assistant_rights"]
    assert "skill_create" in other and not {"query","chat","skill_delete"}.intersection(other)
    web.launch()
    grant(web,roles={"sales":{"skill_create":False}})
    assert web.state()["assistant_policy"]["users"]["S01"]["skill_delete"] is True
    grant(web,users={"S01":{}})
    web.use("S01")
    assert not {"chat","query","skill_create","skill_delete"}.intersection(web.state()["assistant_rights"])


def test_skill_owner_and_independent_create_delete_grants(web):
    grant(web,users={"S01":{"skill_create":True},"S02":{"skill_delete":True}})
    web.use("S01")
    request=uid()
    item=web.cmd("skill_create",key=request,**FIELDS)
    assert web.cmd("skill_create",key=request,**FIELDS)["replayed"]
    row=skills(web)[item["id"]]
    assert row["can_edit"] and not row["can_delete"] and not row["can_manage"]
    advance(web,"skill_publish",item,expect=403)
    advance(web,"skill_delete",item,expect=403)
    item=advance(web,"skill_edit",item,**(FIELDS|{"description":"更新后的说明"}))
    web.use("S02")
    assert item["id"] not in skills(web)
    web.cmd("skill_create",expect=403,**FIELDS)
    advance(web,"skill_delete",item,expect=403)
    advance(web,"skill_edit",item,**FIELDS,expect=403)
    web.launch()
    grant(web,users={"S01":{"skill_delete":True}})
    web.use("S01")
    web.cmd("skill_create",key=request,**FIELDS,expect=403)
    assert not skills(web)[item["id"]]["can_edit"]
    item=advance(web,"skill_delete",item)
    assert skills(web)[item["id"]]["status"]=="回收站"
    advance(web,"skill_restore",item,expect=403)
    assert not web.state()["drafts"]
    assert web.c.get("/api/drafts/"+item["id"]).status_code==403
    web.cmd("draft_confirm",id=item["id"],version=item["version"],discard=True,expect=403)


def test_hidden_library_blocks_own_skill_and_old_command(web):
    request=uid()
    item=web.cmd("skill_create",key=request,**FIELDS)
    grant(web,users={"U0":{"library":False,"skill_create":True,"skill_delete":True}})
    d=web.state()
    assert not d["skills"] and not d["skill_tools"]
    assert not {"skill_create","skill_delete","library"}.intersection(d["assistant_rights"])
    assert "chat" in d["assistant_rights"]
    web.cmd("skill_create",key=request,expect=403,**FIELDS)
    for action in ("skill_edit","skill_publish","skill_delete","skill_restore"):
        advance(web,action,item,expect=403)
    grant(web,users={"U0":{}})
    assert skills(web)[item["id"]]["can_edit"]


def test_lifecycle_assignment_and_recovery_do_not_post_business_rows(web):
    start=web.state()
    md="---\r\nname: 目标核对\r\ndescription: 目标差额\r\ntools: [sales_summary]\r\n---\r\n按签约月计算。"
    item=web.cmd("skill_create",markdown=md)
    key=item["id"]
    row=skills(web)[key]
    assert row["status"]=="草稿" and row["tools"]==["sales_summary"]
    assert row["content"]=="按签约月计算。" and row["name"]=="目标核对"
    assert not web.state()["drafts"]
    web.cmd("skill_create",markdown=md,expect=409)
    advance(web,"skill_restore",item,expect=409)
    draft=item
    item=advance(web,"skill_publish",item)
    assert skills(web)[key]["usable"] and web.state()["assistant_policy"]["roles"]["owner"][key]
    assert not web.state()["assistant_policy"]["roles"]["sales"][key]
    advance(web,"skill_delete",draft,expect=409)
    advance(web,"skill_edit",item,expect=409,**FIELDS)
    web.use("S01")
    assert key not in skills(web)
    web.launch()
    grant(web,roles={"sales":{key:True}},users={"S02":{key:False}})
    web.use("S01")
    row=skills(web)[key]
    assert row["usable"] and not row["can_edit"] and "content" not in row
    web.use("S02")
    assert key not in skills(web)
    web.launch()
    item=advance(web,"skill_disable",item)
    assert skills(web)[key]["status"]=="已停用"
    item=advance(web,"skill_edit",item,**FIELDS)
    assert skills(web)[key]["status"]=="草稿"
    item=advance(web,"skill_publish",item)
    assert not web.state()["assistant_policy"]["roles"]["sales"][key]
    grant(web,users={"S01":{key:True}})
    item=advance(web,"skill_delete",item)
    assert not skills(web)[key]["usable"] and skills(web)[key]["status"]=="回收站"
    assert not web.state()["drafts"] and web.c.get("/api/drafts/"+key).status_code==403
    item=advance(web,"skill_restore",item)
    assert skills(web)[key]["status"]=="草稿"
    advance(web,"skill_publish",item)
    after=web.state()
    assert key not in after["assistant_policy"]["users"]["S01"]
    assert after["totals"]==start["totals"] and after["orders"]==start["orders"]
    assert {"新增技能","编辑技能","发布技能","停用技能","删除技能","恢复技能"} <= {
        a["event"] for a in after["audit"] if a["target"]==key
    }


def test_builtin_skills_and_invalid_markdown(web):
    initial=skills(web)
    builtin=initial["monthly"]
    assert builtin["builtin"] and not any(builtin[k] for k in ("can_manage","can_delete","can_edit"))
    web.cmd("skill_create",**(FIELDS|{"name":builtin["name"]}),expect=409)
    for action in ("skill_edit","skill_delete","skill_disable"):
        response=web.c.post("/api/command",json={"action":action,"key":uid(),"data":{"id":builtin["id"],"version":builtin["version"]}})
        assert response.status_code in (403,404,422)
    web.cmd("skill_delete",id="skill_missing",version=1,expect=404)
    for header in ("description: 没有名称","name: 没有说明","name: 空名单\ndescription: test\ntools: {}",
                   "name: 未知工具\ndescription: test\ntools: [unknown]",
                   "name: 不可写入\ndescription: test\ntools: [create_order_draft]",
                   "name: 未知字段\ndescription: test\nother: no",
                   "name: 语法错误\ndescription: test\ntools: ["):
        web.cmd("skill_create",expect=422,markdown="---\n"+header+"\n---\n业务说明")
    web.cmd("skill_create",markdown="仅有正文",expect=422)
    web.cmd("skill_create",markdown="---\nname: 无正文\ndescription: test\n---\n",expect=422)
    web.cmd("skill_create",markdown="人"*12001,expect=422)
    web.cmd("skill_create",creator="S01",**FIELDS,expect=422)
    assert initial==skills(web)


def test_external_access_can_be_disabled_without_disabling_chat(web):
    details=dict(label="模拟客户端",allow_draft=False,days=1)
    old=web.post("agent/token",details)
    revoked=web.post("agent/token",details)
    web.cmd("revoke_token",id=revoked["id"])
    args=dict(month="2027-09")
    assert agent(web,old["token"],"sales_summary",**args)["net_sales"]=="486000.00"
    grant(web,users={"U0":{"external":False}})
    d=web.state()
    assert "chat" in d["assistant_rights"] and "query" in d["assistant_rights"]
    assert "external" not in d["assistant_rights"] and not d["tokens"]
    web.post("agent/token",details,403)
    agent(web,old["token"],"sales_summary",403,**args)
    grant(web,users={"U0":{"chat":False}})
    d=web.state()
    assert {"external","shop_chat","query"}<=set(d["assistant_rights"]) and "chat" not in d["assistant_rights"]
    grant(web,users={"U0":{"chat":False,"shop_chat":False}})
    assert "query" not in web.state()["assistant_rights"]
    agent(web,revoked["token"],"sales_summary",401,**args)


def test_hidden_entry_rejects_model_access_even_when_order_edit_allowed(web,scripted_model):
    grant(web,users={"U0":{"entry":False}})
    state=web.state()
    assert "order" in state["rights"] and "entry" not in state["assistant_rights"]
    scripted_model("样例录入", "order", {"name":"模拟单位"}, kind="order",expect=403)
    assert not scripted_model.calls and not web.state()["drafts"]
