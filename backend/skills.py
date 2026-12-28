"""Text-only SKILL.md library. Records use a separate encrypted document kind."""
import json,re
import yaml
from sqlalchemy import select
from . import admin, ai_access as acl, config, permissions
from .core import Rule, check_version, get, need, norm, only, require, rights, trace, txt
from .models import Draft,User,uid,now
from agent.extended_schemas import SHOP

KIND="assistant_skill"
BUILTINS=[
    ("marketing","广告投放复盘","店铺与工具消耗、询盘成本和进度","问真实投放时先看 1688 店铺对比、推广方案和计划，再下钻到商品或关键词。用户要求填写、登记、导入或修改运营分析页面的广告监测表时，使用业务接口 ad_batch 或 ad_save 写入台账；只有用户明确要求另行导出广告监测 Excel 报告时才用 accio_ad_monitor。广告询盘与去重有效询盘分开说明。","ad_monitor"),
    ("shop_report","1688 店铺经营","访客、流量渠道、行业排名和客户结构","先查 list_1688_stores。使用获授权的店铺和相同时间范围核对指标，无授权不要编造数字。只读分析，不调整广告。","shop_1688_metrics"),
    ("monthly","销售月报","已审签约、目标达成和上月对比","销售额按签约月，实际回款按到账月。优先给出目标差额，未设置目标时不计算达成率。","sales_summary"),
    ("inquiry","询盘质量","有效、重复、待核与无效询盘","线上询盘按获取月统计，重复不计有效，线下不计入线上询盘。","inquiry_summary"),
    ("deals","成交待办","查询待核对和待选择询盘的已审合同","待选询盘属于待核对的子集。请到成交表确认，聊天中不修改关联。","deal_queue"),
    ("cash","回款分析","实际到账、退款与分配情况","按到账日期计算净到账，区分已分配和未分配，不用销售额代替回款。","cash_summary"),
]

def matches(items,u,flags,text,shop):
    """Only rank published, opted-in skills which the caller may select here."""
    if "library" not in flags:return ""
    def clean(value):
        value=re.sub(r"[\s_—-]","",norm(value).casefold())
        return re.sub(r"(?<!\d)0?(\d{1,2})[.月]0?(\d{1,2})(?:日|号)?(?!\d)",r"\1.\2",value)
    query=clean(text)
    ranks=[]
    for item in items:
        if (not item.get("auto") or (item.get("channel")=="agent1688")!=shop
            or acl.usable(u,item,flags)):continue
        # Name, purpose and quoted business vocabulary work across subjects.
        # Do not use file contents, previous answers or tool output as triggers.
        name=clean(item["name"])
        purpose=clean(item["description"])
        full=bool(name and name in query)
        phrases=re.findall(r'[「“"‘]([^」”"’\n]{2,80})[」”"’]',item["content"]+"\n"+item["description"])
        exact=max((len(k) for p in phrases if (k:=clean(p)) and re.search(re.escape(k)+r"(?!\d)",query)),default=0)
        terms=set(re.findall(r"(?=([\u4e00-\u9fff]{2}))",name+" "+purpose))
        terms.update(re.findall(r"[a-z][a-z0-9]{2,}",name+" "+purpose))
        words={t for t in terms if t and t in query}
        score=2000*full+20*exact+sum(3 if w in name else 1 for w in words)
        if score>=3:ranks.append((score,item["id"]))
    ranks.sort(reverse=True)
    if not ranks or len(ranks)>1 and ranks[0][0]==ranks[1][0]:return ""
    return ranks[0][1]


def catalog(s):
    result=[dict(id=k,name=n,description=desc,content=body,tools=[tool],builtin=True,
                 author="系统内置",creator="",version=1,status="已发布") for k,n,desc,body,tool in BUILTINS]
    for doc,name in s.execute(select(Draft,User.name).join(User,User.id==Draft.actor_id)
                              .where(Draft.kind==KIND).order_by(Draft.created_at.desc())):
        record=json.loads(config.decrypt(doc.payload_enc))
        result.append(dict(**record,id=doc.id,version=doc.version,status=doc.status,builtin=False,
                           creator=doc.actor_id,author=name))
    return result

def visible(u,flags,items):
    if "library" not in flags:return []
    result=[]
    manager="admin" in rights(u)
    for v in items:
        shop=v.get("channel")=="agent1688"
        if shop and "shop_chat" not in flags:continue
        own=v["creator"]==u.id
        custom=not v["builtin"]
        assigned=acl.configured(u,v["id"]) and v["status"]=="已发布"
        why=acl.usable(u,v,flags)
        if not (manager or (own and custom and ("skill_create" in flags or "skill_delete" in flags)) or (assigned and not why)):continue
        item={k:x for k,x in v.items() if k not in ("creator","scope_version")}
        if not manager and not own and custom:item.pop("content",None)
        item.update(usable=not why,reason=why,can_manage=manager and custom,
            can_delete=custom and (own or manager) and "skill_delete" in flags and v["status"]!="回收站",
            can_edit=custom and (manager and v["status"]!="回收站" or
                     own and "skill_create" in flags and v["status"] in ("已停用","草稿")))
        result.append(item)
    return result

def scope(u,flags,items):
    """Invalidate prior responses on role, data scope or effective capability changes."""
    flags=flags-{"shop_chat","developer","shell"}-acl.INSTALL_GRANTS
    active=[(x["id"],x.get("scope_version",x["version"]),x["status"]) for x in items if not acl.usable(u,x,flags)]
    return config.sign("chat-scope",config.serialize([u.id,u.team,u.department_id,u.role,permissions.access(u),sorted(flags),sorted(active)]))

def legacy_scope(u,flags,items):
    old_levels={k:v for k,v in permissions.access(u).items() if k not in ("ads","online")}
    old_flags=flags-{"files","compute","shop","playbooks","shop_chat","developer","shell"}-acl.INSTALL_GRANTS
    active=[(x["id"],x.get("scope_version",x["version"]),x["status"]) for x in items if x["id"] not in ("marketing","shop_report") and not acl.usable(u,x,old_flags)]
    return config.sign("chat-scope",config.serialize([u.id,u.team,u.department_id,u.role,old_levels,sorted(old_flags),active]))

def snapshot(s,u,info):
    flags=acl.flags(u,info)
    items=catalog(s) if "library" in flags or "admin" in rights(u) else []
    data=dict(assistant_rights=sorted(flags),query_concurrency=acl.query_concurrency(u),chat_scope=scope(u,flags,items),skills=visible(u,flags,items),
              skill_tools=[dict(id=k,title=v) for k,v in acl.TOOL_NAMES.items()
                           if "library" in flags and (k in acl.allowed_tools(u) or "admin" in rights(u))])
    # Executable skills from the unified hub are selectable from the same
    # agent editor as personal and built-in text skills. They are deliberately
    # a separate view so the legacy ``skills`` contract stays compatible.
    from . import agent_policy, skill_hub
    if "library" in flags or "admin" in rights(u):
        unified=agent_policy.full_access(u) or "admin" in rights(u)
        hub=skill_hub.available(s,u,None if unified else "chat")
        data["agent_skills"]=[dict(id="hub:"+item["id"],name=item["name"],
                                    description=item["description"],channel=item.get("channel","all"),
                                    usable=item["status"]=="ready",status=item["status"],
                                    source=item.get("source","local"),missing=item.get("missing",[]))
                            for item in hub]
    from . import office_tools
    data["office_skills"] = office_tools.menu(u, flags)
    if "shop_chat" in flags:
        from .shop_agent import scope as shop_scope
        data["shop_chat_scope"]=shop_scope(u,flags)
    if "admin" in rights(u):data["assistant_policy"]=acl.editor(s,u,items)
    return data

def read_markdown(raw):
    raw=txt(raw,"SKILL.md",12000).lstrip("\ufeff").replace("\r\n","\n")
    parts=re.split(r"^---[ \t]*$",raw,maxsplit=2,flags=re.M)
    need(len(parts)==3 and not parts[0].strip() and len(parts[1])<=2400,"请使用 --- 包围技能名称、说明和工具列表")
    try:
        # Only flat metadata and a list of tool identifiers are supported.
        depth=0
        for event in yaml.parse(parts[1],Loader=yaml.SafeLoader):
            need(not getattr(event,"anchor",None) and not getattr(event,"tag",None),"技能头不支持引用或自定义标签")
            if isinstance(event,(yaml.MappingStartEvent,yaml.SequenceStartEvent)):depth+=1
            if isinstance(event,(yaml.MappingEndEvent,yaml.SequenceEndEvent)):depth-=1
            need(depth<=2,"技能头格式过于复杂")
        meta=yaml.safe_load(parts[1])
    except (yaml.YAMLError,ValueError,RecursionError):
        raise Rule("技能头格式不正确，请检查 name、description 和 tools") from None
    only(meta,("name","description","tools","version","channel","auto"))
    meta.pop("version",None)
    return meta|dict(content=parts[2])

def fields(u,d):
    if "markdown" in d:
        only(d,("markdown",))
        d=read_markdown(d["markdown"])
    only(d,("name","description","content","tools","channel","auto"))
    channel=d.get("channel","chat")
    need(channel in ("chat","agent1688") and type(d.get("auto",False)) is bool,"请核对技能所属的智能体和匹配方式。")
    if channel=="agent1688":acl.require_flag(u,"shop_chat")
    name=txt(d.get("name"),"技能名称",50).strip()
    need(not any(c in name for c in "/\\\n\r\t") and not name.startswith("test:"),"请使用简短的技能名称")
    tools=d.get("tools",[])
    need(isinstance(tools,list) and len(tools)<=len(acl.TOOL_NAMES) and
         all(isinstance(t,str) and t in acl.TOOL_NAMES for t in tools),"只能选择已开放的业务工具")
    need("admin" in rights(u) or set(tools)<=acl.allowed_tools(u),"无权使用所选工具",403)
    if channel=="agent1688":
        need(set(tools)<=set(SHOP),"1688 智能体只可选择店铺查询工具。",403)
    return dict(name=name,channel=channel,auto=d.get("auto",False),description=txt(d.get("description"),"用途说明",240),
                content=txt(d.get("content"),"技能内容",8000),tools=list(dict.fromkeys(tools)),updated_at=now())

def authorize(s,u,action,d):
    acl.require_flag(u,"library")
    if action=="skill_create":
        acl.require_flag(u,"skill_create")
        return None
    doc=get(s,Draft,d.get("id"))
    need(doc.kind==KIND,"只允许操作自定义技能",403)
    if json.loads(config.decrypt(doc.payload_enc)).get("channel")=="agent1688":acl.require_flag(u,"shop_chat")
    manager="admin" in rights(u)
    if action=="skill_delete":
        acl.require_flag(u,"skill_delete")
        need(manager or doc.actor_id==u.id,"只能删除本人创建的技能",403)
    elif action=="skill_edit":
        need(manager or doc.actor_id==u.id and "skill_create" in acl.flags(u),"无权编辑此技能",403)
    else:require(u,"admin")
    return doc

TRANSITIONS={
    "skill_create":("新增技能",(),"草稿"),"skill_edit":("编辑技能",("草稿","已停用"),"草稿"),
    "skill_publish":("发布技能",("草稿","已停用"),"已发布"),
    "skill_disable":("停用技能",("已发布",),"已停用"),
    "skill_delete":("删除技能",("草稿","已发布","已停用"),"回收站"),
    "skill_restore":("恢复技能",("回收站",),"草稿"),
}

def mutate(s,u,d,action):
    doc=authorize(s,u,action,d)
    label,before,after=TRANSITIONS[action]
    publishing=action=="skill_edit" and d.get("publish") is True
    if publishing:
        require(u,"admin")
        label,before,after="编辑并发布技能",("已发布",),"已发布"
    if doc:
        check_version(doc,d.get("version"))
        need(doc.status in before,"技能状态已变化，请刷新后再试",409)
    if action in ("skill_create","skill_edit"):
        exclude={"id","version","publish"} if publishing else {"id","version"}
        data=fields(u,d if doc is None else {k:v for k,v in d.items() if k not in exclude})
        if publishing:
            current=json.loads(config.decrypt(doc.payload_enc))
            need(current.get("channel","chat")==data["channel"] and set(data["tools"])==set(current["tools"]),
                 "更换智能体或工具范围需先停用，修改后重新授权。",403)
            data["scope_version"]=current.get("scope_version",doc.version)
    else:
        only(d,("id","version"))
        data=json.loads(config.decrypt(doc.payload_enc))
    if after!="回收站":
        need(not any(x["status"]!="回收站" and (not doc or doc.id!=x["id"]) and
                     norm(x["name"]).casefold()==norm(data["name"]).casefold() for x in catalog(s)),
             "已有同名技能，请更换名称",409)
    if not doc:
        doc=Draft(id="skill_"+uid(),actor_id=u.id,kind=KIND,origin="library",model_name="",request_key="skill:"+uid())
        s.add(doc)
    else:doc.version+=1
    data["updated_at"]=now()
    doc.status=after
    doc.payload_enc=config.encrypt(config.serialize(data))
    doc.fingerprint=config.hash_body(data)
    ws=permissions.workspace(u)
    old=acl.settings(u)
    updated=old|dict(version=old.get("version",0)+1)
    if not publishing and action in ("skill_edit","skill_delete","skill_restore"):
        for k in ("roles","users"):
            updated[k]={key:{f:val for f,val in row.items() if f!=doc.id} for key,row in old.get(k,{}).items()}
    ws.options={**ws.options,"assistants":updated}
    s.flush()
    trace(s,u,label,doc.id,after+" · v"+str(doc.version))
    if publishing:
        return dict(id=doc.id,version=doc.version,message="已保存并发布，新对话和下一次提问使用新规则")
    msg={"skill_publish":"已发布，请在助手权限中分配给成员","skill_delete":"已移入回收站","skill_restore":"已恢复为草稿，需重新发布"}
    return dict(id=doc.id,version=doc.version,message=msg.get(action,"技能已停用" if action=="skill_disable" else "已保存技能草稿"))
