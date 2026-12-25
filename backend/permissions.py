"""Per-workspace business permissions. System administration is never a table grant."""
from sqlalchemy.orm import object_session
from .models import Workspace, now

TABLES = [
    ("inquiries","运营询盘","客户与询盘","登记、核对询盘和店铺"),
    ("ads","广告监测表","运营分析","按店铺登记投放、阶段数据和月度费用计划"),
    ("online","营销二部线上数据分析表","运营分析","按权限汇总询盘、成交与投放，编辑权限可写复盘备注"),
    ("clients","客户跟进","客户与询盘","建档、接收和跟进客户"),
    ("daily","每日下单登记","销售台账","登记订单、修改退回的订单"),
    ("details","汇总明细表","销售台账","可编辑月度备注，金额自动汇总"),
    ("manager","艾总汇总表","销售台账","可编辑月度备注，金额自动汇总"),
    ("slips","销售群报单","成交表","录入报单、补单号和店铺"),
    ("contracts","已审合同","成交表","运营与负责人可选询盘、核对成交，订单审核独立授权"),
    ("cash","财务回款","财务与管理","登记到账、退款和分配流水"),
    ("approval","订单审核","财务与管理","通过、退回和调整合同金额"),
    ("plans","销售目标","目标与预算","设置销售人员的月度目标"),
    ("budgets","客户预算","目标与预算","设置客户的销售和回款预算"),
    ("insights","经营总览","财务与管理","可编辑月度备注，指标自动计算"),
    ("drafts","录入草稿","智能体","仅限本人，智能录入还需对应业务表可编辑"),
]
KEYS={r[0] for r in TABLES}
LEVELS={"hidden":"不可见","read":"只读","edit":"可编辑"}
SUMMARY=("details","manager","insights","online")
KINDS={"order":"daily","inquiry":"inquiries","slip":"slips"}
def row(edit="",read=""):
    return {k:"edit" if k in edit.split() else "read" if k in read.split() else "hidden" for k in KEYS}

DEFAULTS={
    "owner":{k:"edit" for k in KEYS},
    "admin":row(),
    "manager":row("plans","daily details manager inquiries slips contracts cash insights budgets ads online"),
    "leader":row("daily clients inquiries approval plans budgets drafts contracts","details manager slips"),
    "sales":row("daily clients budgets drafts contracts","details manager inquiries slips plans"),
    "ops":row("inquiries slips drafts contracts ads online"),
    "finance":row("cash"),
}

def workspace(u):
    s=object_session(u)
    if s is None:
        raise RuntimeError("需在当前业务会话内校验角色权限")
    if "policy_workspace" not in s.info:
        s.info["policy_workspace"]=s.get(Workspace,"main")
    return s.info["policy_workspace"]

def matrix(ws):
    saved=ws.options.get("table_policy",{})
    return {r:base|saved.get(r,{}) for r,base in DEFAULTS.items()}

def access(u):
    ws=workspace(u)
    from . import agent_policy
    if agent_policy.full_access(u):
        return {k:"edit" for k in KEYS}
    return DEFAULTS[u.role]|ws.options.get("table_policy",{}).get(u.role,{})

# The three levels unlock only named operations. Formulas and audit history have no write action.
ACTIONS={
    "inquiries":("view_inquiries","inquiry inquiry_review"),
    "clients":("view_clients","customer"),
    "ads":("view_ads","edit_ads"),
    "online":("view_online","edit_online"),
    "daily":("view_orders report","order"),
    "details":("report",""),
    "manager":("report",""),
    "slips":("view_slips deals","slip"),
    "contracts":("view_contracts deals","edit_contracts"),
    "cash":("view_cash","receipt"),
    "approval":("view_approval","approve"),
    "plans":("view_goals view_plan","plan"),
    "budgets":("view_budgets view_plan","budget"),
    "insights":("overview",""),
    "drafts":("view_drafts",""),
}
def table_rights(role,levels):
    out={"admin"} if role in ("owner","admin") else set()
    for key,(read,edit) in ACTIONS.items():
        if levels[key] in ("read","edit"):out.update(read.split())
        if levels[key]=="edit":out.update(edit.split())
    if "edit_contracts" in out and role in ("ops","owner"):out.add("verify_contracts")
    if "customer" in out and role in ("owner","leader","manager","admin"):out.add("assign")
    if levels["drafts"]=="edit" and any(k in out for k in KINDS):out.add("draft")
    if role!="admin" or out-{"admin"}:out.add("agent")
    return out

def rights(u):
    from .ai_access import configured
    out=table_rights(u.role,access(u))
    if not configured(u,"external"):out.discard("agent")
    return out

def manageable(u):
    if u.role=="owner":return list(DEFAULTS)
    return [r for r in DEFAULTS if r not in ("owner","admin")] if u.role=="admin" else []

def editor(u):
    ws=workspace(u)
    return dict(version=ws.options.get("policy_version",0),roles=matrix(ws),defaults=DEFAULTS,
                manageable=manageable(u),tables=[dict(id=k,title=t,group=g,help=h) for k,t,g,h in TABLES])

def save(s,u,d):
    from .core import need,only,require,trace,ROLES
    require(u,"admin")
    only(d,("version","roles"))
    ws=workspace(u)
    v=ws.options.get("policy_version",0)
    need(type(d.get("version")) is int and d["version"]==v,"权限已由其他管理员修改，请重新加载后核对",409,"STALE_VERSION")
    changes=d.get("roles")
    need(isinstance(changes,dict) and changes,"请选择需要修改的角色")
    rows=matrix(ws)
    for role,values in changes.items():
        need(role in manageable(u),"没有权限修改该角色",403,"FORBIDDEN")
        need(isinstance(values,dict) and set(values)==KEYS and all(isinstance(v,str) and v in LEVELS for v in values.values()),"表或权限级别有误，请重新加载")
        for key,title,_,_ in TABLES:
            old,new=rows[role][key],values[key]
            if old!=new:trace(s,u,"修改表权限",role+"."+key,f"{ROLES[role]} · {title} · {LEVELS[old]} → {LEVELS[new]}")
        if rows[role]!=values:s.info.setdefault("changed_grants",set()).add("role:"+role)
        rows[role]=values
    ws.options={**ws.options,"table_policy":rows,"policy_version":v+1}
    return dict(version=v+1,message="角色权限已保存")

def note_key(u,month,table):
    # Do not share an individual's commentary with unrelated sellers.
    scope="team:"+u.team if u.role=="leader" else "user:"+u.id if u.role in ("sales","ops") else "workspace"
    return f"{table}/{month}/{scope}"

def notes(u,month):
    entries=workspace(u).options.get("summary_notes",{})
    levels=access(u)
    return {k:entries[n] for k in SUMMARY if levels[k]!="hidden" and (n:=note_key(u,month,k)) in entries}

def require_note(u,d):
    from .core import need
    t=d.get("table")
    need(t in SUMMARY and access(u)[t]=="edit","没有权限修改此表的月度备注",403,"FORBIDDEN")

def save_note(s,u,d):
    from .core import only,period,txt,trace,need
    require_note(u,d)
    only(d,("table","month","text","version"))
    ws=workspace(u)
    table=d["table"]
    month=period(d.get("month"))
    key=note_key(u,month,table)
    entries=ws.options.get("summary_notes",{})
    v=entries.get(key,{}).get("version",0)
    need(type(d.get("version")) is int and d["version"]==v,"月度备注已更新，请刷新后核对",409,"STALE_VERSION")
    entry=dict(text=txt(d.get("text"),"月度备注",400,False),version=v+1,author=u.name,at=now())
    ws.options={**ws.options,"summary_notes":{**entries,key:entry}}
    trace(s,u,"修改月度备注",table,month)
    return dict(message="月度备注已保存",version=v+1)
