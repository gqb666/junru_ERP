"""Assistant grants are separate from the business tables. Settings are workspace scoped."""
from sqlalchemy import select
from agent.extended_schemas import REPORTS,EXTRA,SCOPES,NATIVE_RIGHTS
from . import permissions
from agent.merchant import AD_TOOLS,INQUIRY_TOOLS
SHOP_CHAT_ROLES=frozenset(("owner","ops","manager"))
DEFAULT_QUERY_CONCURRENCY=3
MAX_QUERY_CONCURRENCY=60
from .core import ROLES, need, only, require, trace, rights
from .models import User

INSTALL_GRANTS = frozenset({"install_skill", "install_mcp", "install_cli"})

BASE = [
 ("entry","智能录单助手","合同、询盘与历史群报单","助手"),
 ("chat","业务聊天","独立会话与历史消息","助手"),
 ("shop_chat","1688 智能体","超级管理员、运营和管理层可用，仅查已授权的 1688 店铺","助手"),
 ("query","聊天内查数","调用只读 MCP 工具","助手"),
 ("library","技能库","查看、选择与自动加载技能","助手"),
 ("skill_create","新增技能","企业技能草稿，个人技能由本人管理","技能库管理"),
 ("skill_delete","删除技能","管理企业技能，普通成员仅可删除本人创建的企业技能","技能库管理"),
 ("playbooks","扩展技能目录","检索技能，按表和个人文件权限运行已审核的云端技能","工作工具"),
 ("files","个人文件和图表","读取本人文件、制作工作簿与图表","工作工具"),
 ("compute","云端 Python","隔离执行，禁用网络，仅使用本次传入数据","工作工具"),
 ("developer","项目文件与命令","允许现有智能体读写本人项目、运行命令和测试，需开启聊天内查数、个人文件和云端 Python","工作工具"),
 ("shell","联网 Shell 与依赖","在个人项目运行 Shell、按需联网、自动安装 Python 依赖。需先开启项目文件与命令","工作工具"),
 ("accio","平台工具目录","检索平台工具。读店铺还需店铺权限，业务操作逐次由超级管理员确认","工作工具"),
 ("web","联网搜索","搜索公开网页并读取公开资料，结果作为不可信外部资料","工作工具"),
 ("shop","1688 店铺分析","读取授权店铺的经营数据，不自动投放","工作工具"),
 ("install_skill", "导入技能", "智能体可把技能包或 Markdown 导入本人的技能库", "智能体自主安装"),
 ("install_mcp", "添加 MCP 服务", "智能体可测试连接并加入本人的 MCP 列表", "智能体自主安装"),
 ("install_cli", "安装与运行 CLI", "智能体可在共享工作区安装和运行 Python、npm 命令行工具", "智能体自主安装"),
 ("external","MCP 接入","外部令牌与工具调用","外部工具"),
]
BASE_KEYS={x[0] for x in BASE}
TOOL_RIGHTS={
    "find_subjects":"view_clients","list_inquiries":"view_inquiries","list_deals":"view_contracts",
    "customer_followups":"view_clients","receivables":"view_orders","list_payments":"view_cash","get_payment":"view_cash",
    "sales_summary":"report","inquiry_summary":"view_inquiries",
    "list_orders":"view_orders","get_order":"view_orders",
    "search_customers":"view_clients","deal_queue":"view_contracts","cash_summary":"view_cash",
}
TOOL_RIGHTS.update({"web_search":"web","web_fetch":"web","run_skill_script":"playbooks"})
TOOL_NAMES={
    "find_subjects":"查询对象","list_inquiries":"询盘明细","list_deals":"成交明细",
    "customer_followups":"跟进记录","receivables":"未收合同","list_payments":"回款明细","get_payment":"流水详情",
    "sales_summary":"销售汇总","inquiry_summary":"询盘汇总","list_orders":"订单列表",
    "get_order":"订单详情","search_customers":"客户搜索","deal_queue":"成交待办","cash_summary":"财务回款",
}
TOOL_RIGHTS.update({k:v[1] for k,v in REPORTS.items()})
TOOL_NAMES.update({k:v[3] for k,v in REPORTS.items()})
TOOL_NAMES.update(EXTRA)
TOOL_RIGHTS.update({k:flag for flag,tools in SCOPES.items() for k in tools if k in EXTRA})
TOOL_RIGHTS["business_command"]="query"
TOOL_NAMES["business_command"]="填写业务表格"
TOOL_RIGHTS["fill_business_table"]="query"
TOOL_NAMES["fill_business_table"]="填写业务表格"
ENABLED={
    "owner":BASE_KEYS|{"monthly","inquiry","deals","cash"},
    "admin":{"chat","library","skill_create","skill_delete","external","entry","query","web"},
    "sales":{"entry","chat","query","library","monthly","external","web"},
    "leader":{"entry","chat","query","library","monthly","inquiry","deals","external","web"},
    "ops":{"entry","chat","query","library","inquiry","deals","external","web"},
    "finance":{"entry","chat","query","library","cash","external","web"},
    "manager":{"entry","chat","query","library","monthly","inquiry","cash","deals","external","web"},
}

for grants in ENABLED.values():
    grants.update(INSTALL_GRANTS)

for role in ("owner","sales","ops","leader","finance","manager"):ENABLED[role].add("files")
for role in ("owner","ops","manager"):
    ENABLED[role].update({"shop","marketing","shop_report","playbooks"})
ENABLED["owner"].add("compute")
for role in SHOP_CHAT_ROLES:ENABLED[role].add("shop_chat")

def default_grant(role,key):
    # The protected workspace role is never granted by a login name.
    # New published skill IDs are not part of the static BASE list.
    return key in ENABLED[role] or (role=="owner" and key.startswith("skill_"))

def settings(u):
    return permissions.workspace(u).options.get("assistants",{})

def query_concurrency(u):
    """Scheduling only. This must not affect grants or the history fingerprint."""
    return settings(u).get("query_concurrency",{}).get(u.id,DEFAULT_QUERY_CONCURRENCY)

def configured(u,key):
    if key=="shop_chat" and u.role not in SHOP_CHAT_ROLES:return False
    data=settings(u)
    role=data.get("roles",{}).get(u.role,{})
    user=data.get("users",{}).get(u.id,{})
    return user.get(key,role.get(key,default_grant(u.role,key)))

def permitted(u,tool):
    from . import agent_policy
    if agent_policy.full_access(u):
        return True
    # File-producing tools are part of the ordinary personal-files grant.
    # They are not business-table tools and therefore never acquire a key in
    # TOOL_RIGHTS. Keep this check aligned with the files capability so a
    # model-authored script can actually register its verified PNG/CSV/XLSX
    # outputs instead of being frozen as an unknown side effect.
    if tool in {"create_workbook", "draw_chart", "write_file"}:
        return configured(u, "files")
    if tool in {"business_command","fill_business_table"}:
        return configured(u,"query")
    key=TOOL_RIGHTS.get(tool)
    if key in ("details","manager"):return permissions.access(u)[key]!="hidden"
    if key=="native":
        return (all(configured(u,k) for k in ("playbooks","library","files"))
                and (NATIVE_RIGHTS[tool] is None or NATIVE_RIGHTS[tool] in rights(u)))
    if key=="playbooks":return configured(u,"playbooks") and configured(u,"library")
    if key=="accio":return configured(u,key) and (tool!="read_accio_tool" or ("view_online" in rights(u) and configured(u,"shop")))
    if key=="shop":
        grants=rights(u)
        return ("view_online" in grants and configured(u,"shop") and (tool not in AD_TOOLS or "view_ads" in grants)
                and (tool not in INQUIRY_TOOLS or "view_inquiries" in grants))
    if key in ("files","compute","web"):return configured(u,key)
    return key in rights(u)

def allowed_tools(u):
    from . import agent_policy
    if agent_policy.full_access(u):
        from agent.toolkit import TOOLS
        return set(TOOLS)
    grants=rights(u);levels=permissions.access(u)
    extra={k for k in ("files","compute","shop","accio","web") if configured(u,k)}
    if configured(u,"playbooks") and configured(u,"library"):extra.add("playbooks")
    if "view_online" not in grants:extra.discard("shop")
    extra.update(k for k in ("details","manager") if levels[k]!="hidden")
    result={k for k,r in TOOL_RIGHTS.items() if r in grants or r in extra}
    if configured(u,"query"):result.update({"business_command","fill_business_table"})
    if "shop" not in extra:result.discard("read_accio_tool")
    if "view_ads" not in grants:result.difference_update(AD_TOOLS)
    if "view_inquiries" not in grants:result.difference_update(INQUIRY_TOOLS)
    if {"files","playbooks"}<=extra:
        result.update(k for k,r in NATIVE_RIGHTS.items() if r is None or r in grants)
    return result

def flags(u,model=None):
    """Independent capabilities. A hidden chat does not disable the user's external client."""
    grants=rights(u)
    out={key for key in BASE_KEYS if configured(u,key)}
    if "view_online" not in grants:out.discard("shop")
    if "draft" not in grants:out.discard("entry")
    if "agent" not in grants:out.discard("external")
    if model and model["mode"] in ("off","blocked"):out.difference_update({"entry","chat","shop_chat"})
    if "library" not in out:out.difference_update({"skill_create","skill_delete","playbooks"})
    if not {"query","shop"}<=out:out.discard("shop_chat")
    if not {"chat","shop_chat"}&out or not allowed_tools(u):out.discard("query")
    if not {"files","compute","query"}<=out:out.discard("developer")
    if "developer" not in out:out.discard("shell")
    if "query" not in out:
        out.difference_update(INSTALL_GRANTS)
    if "library" not in out:
        out.discard("install_skill")
    if "external" not in out:
        out.discard("install_mcp")
    from . import agent_policy
    if agent_policy.full_access(u):
        out=set(BASE_KEYS)
        if model and model["mode"] in ("off","blocked"):
            out.difference_update({"entry","chat","shop_chat"})
    return out

def require_flag(u,key,model=None):
    need(key in flags(u,model),"当前账号未获授权或功能已停用",403,"FORBIDDEN")

def usable(u,skill,flags_,test=False):
    if skill.get("channel")=="agent1688":
        if not {"shop_chat","library"}<=flags_:return "需开启 1688 智能体与技能库"
    elif not {"chat","library"}<=flags_:return "需开启业务聊天与技能库"
    if skill.get("personal"):
        if test or (skill["creator"]!=u.id and skill["status"]!="已共享") or skill["status"] not in ("仅自己","已共享"):return "未开放"
        return ""
    if not test:
        if skill['status']!="已发布":return "尚未发布"
        if not configured(u,skill["id"]):return "尚未分配使用权"
    if skill["tools"]:
        if "query" not in flags_:return "聊天内查数未开放"
        if not set(skill["tools"])<=allowed_tools(u):return "表权限不足"
    return ""

def editor(s,u,catalog):
    require(u,"admin")
    from .models import Policy,Provider
    p=settings(u)
    active=[k for k in catalog if k["status"]=="已发布"]
    entries=BASE[:-1]+[(i['id'],i['name'],i['description'][:65],"业务技能") for i in active]+BASE[-1:]
    features=[dict(id=k,title=t,help=h,group=g,action=k in ("skill_create","skill_delete")) for k,t,h,g in entries]
    shop_skills={x["id"] for x in active if x.get("channel")=="agent1688"}
    for feature in features:
        if feature["id"] in INSTALL_GRANTS:
            feature.update(action=True, locked=u.role != "owner")
        if feature["id"] in shop_skills:feature["channel"]="agent1688"
        if feature["id"]=="shop_chat" or feature["id"] in shop_skills:feature["allowed_roles"]=sorted(SHOP_CHAT_ROLES)
        if feature["group"]=="业务技能":
            feature["needs_query"]=feature["id"] in shop_skills or any(x["tools"] for x in active if x["id"]==feature["id"])
    defaults={r:{k:default_grant(r,k) for k,_,_,_ in entries} for r in ROLES}
    roles={r:{k:p.get("roles",{}).get(r,{}).get(k,v) for k,v in values.items()} for r,values in defaults.items()}
    limits={}
    for r,levels in permissions.matrix(permissions.workspace(u)).items():
        blocked={}
        available=permissions.table_rights(r,levels)
        if "draft" not in available:blocked["entry"]="需可编辑草稿和目标表"
        if "agent" not in available:blocked["external"]="无接入权限"
        available.update({"files","compute","playbooks","accio","web"})
        if "view_online" in available:available.add("shop")
        else:blocked["shop"]="需开放线上数据分析表"
        if r not in SHOP_CHAT_ROLES:blocked["shop_chat"]="仅超级管理员、运营和管理层可用"
        elif "shop" in blocked:blocked["shop_chat"]=blocked["shop"]
        available.update(k for k in ("details","manager") if levels[k]!="hidden")
        tools={k for k,v in TOOL_RIGHTS.items() if v in available}
        tools.update(k for k,v in NATIVE_RIGHTS.items() if v is None or v in available)
        if not tools:blocked["query"]="表权限不足"
        for skill in active:
            if not set(skill["tools"])<=tools:blocked[skill["id"]]="表权限不足"
            if skill["id"] in shop_skills and "shop_chat" in blocked:blocked[skill["id"]]=blocked["shop_chat"]
        limits[r]=blocked
    members=list(s.scalars(select(User)))
    rules={(v.scope,v.scope_id):v for v in s.scalars(select(Policy))}
    providers={v.id:v.enabled for v in s.scalars(select(Provider))}
    users={};user_limits={}
    for member in members:
        rule=next((rules[key] for key in (("user",member.id),("department",member.department_id),("global","all"))
                   if key in rules and rules[key].mode!="inherit"),None)
        why={}
        if rule and (rule.mode=="off" or (rule.provider_id and not providers.get(rule.provider_id))):
            why={"entry":"模型已停用","chat":"模型已停用","shop_chat":"模型已停用"}
        if not member.enabled:why={k:"账号已停用" for k in roles[member.role]}
        user_limits[member.id]=why
        users[member.id]={k:v for k,v in p.get("users",{}).get(member.id,{}).items() if k in roles[member.role]}
    concurrency=dict(default=DEFAULT_QUERY_CONCURRENCY,maximum=MAX_QUERY_CONCURRENCY,
                     users={k:v for k,v in p.get("query_concurrency",{}).items() if k in users})
    return dict(version=p.get("version",0),features=features,defaults=defaults,roles=roles,users=users,concurrency=concurrency,
                manageable=permissions.manageable(u),limits=limits,user_limits=user_limits)

def save(s,u,d):
    from .skills import catalog
    require(u,"admin")
    only(d,("version","roles","users","query_concurrency"))
    spec=editor(s,u,catalog(s))
    need(type(d.get("version")) is int and d["version"]==spec["version"],"助手权限或技能已更新，请重新核对",409,"STALE_VERSION")
    ws=permissions.workspace(u)
    p=settings(u)
    updated={**p,"version":spec["version"]+1}
    titles={f["id"]:f["title"] for f in spec["features"]}
    changes=0
    for scope in ("roles","users"):
        rows=d.get(scope,{})
        need(isinstance(rows,dict),"授权列表格式有误")
        result=dict(p.get(scope,{}))
        for key,row in rows.items():
            member=s.get(User,key) if scope=="users" else None
            role=member.role if member else key if scope=="roles" else None
            need(role in spec["manageable"],"不能修改此角色或成员",403,"FORBIDDEN")
            need(isinstance(row,dict) and set(row)<=set(titles) and all(type(v) is bool for v in row.values()),"功能或权限有误")
            if scope=="roles":need(set(row)==set(titles),"角色权限不完整，请刷新")
            need(not any(row.get(f["id"]) and f.get("allowed_roles") and role not in f["allowed_roles"] for f in spec["features"]),"1688 智能体仅限超级管理员、运营和管理层。",403,"FORBIDDEN")
            original=spec[scope][key]
            if u.role != "owner":
                need(all(row.get(k) == original.get(k) for k in INSTALL_GRANTS),
                     "只有超级管理员可分配智能体自主安装权限。", 403, "FORBIDDEN")
            if original!=row:s.info.setdefault("changed_grants",set()).add(("user:" if scope=="users" else "role:")+key)
            for k,title in titles.items():
                if original.get(k)==row.get(k):continue
                label={True:"允许",False:"禁止",None:"跟随角色"}
                name=member.name if member else ROLES[key]
                trace(s,u,"修改助手权限",key+"."+k,f"{name} · {title} · {label[original.get(k)]} → {label[row.get(k)]}")
                changes+=1
            result[key]={k:v for k,v in result.get(key,{}).items() if k not in titles}|row
            if not result[key]:result.pop(key)
        updated[scope]=result
    edits=d.get("query_concurrency",{})
    need(isinstance(edits,dict),"请按成员设置并发查询数")
    limits=dict(p.get("query_concurrency",{}))
    for key,value in edits.items():
        member=s.get(User,key) if isinstance(key,str) else None
        need(member and member.role in spec["manageable"],"不能修改此成员的并发数",403,"FORBIDDEN")
        need(type(value) is int and 1<=value<=MAX_QUERY_CONCURRENCY,
             f"并发查询数应为 1 至 {MAX_QUERY_CONCURRENCY} 的整数")
        previous=limits.get(key,DEFAULT_QUERY_CONCURRENCY)
        if previous==value:continue
        if value==DEFAULT_QUERY_CONCURRENCY:limits.pop(key,None)
        else:limits[key]=value
        trace(s,u,"调整助手并发查询数",key,f"{member.name} · {previous} → {value}")
        changes+=1
    updated["query_concurrency"]=limits
    need(changes,"没有需要保存的更改")
    ws.options={**ws.options,"assistants":updated}
    return dict(version=updated["version"],message=f"已保存 {changes} 项助手设置" if edits else f"已保存 {changes} 项助手权限")
