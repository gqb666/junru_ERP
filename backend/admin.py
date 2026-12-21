from __future__ import annotations
import time,secrets
from urllib.parse import urlsplit
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError,InvalidHashError
from sqlalchemy import select
from .core import *
from .models import *
from .reports import attrs
from . import config

hasher=PasswordHasher()
def check_password(pw):
    need(isinstance(pw,str) and 10<=len(pw)<=128 and pw.strip()==pw,'密码需为 10 至 128 位，首尾不能有空格')
    need(len(set(pw))>=5,'密码过于简单，请使用更多不同字符')
    return hasher.hash(pw)

def verifies(hashed,raw):
    if not hashed or not isinstance(raw,str) or len(raw)>128:return False
    try:return hasher.verify(hashed,raw)
    except (VerificationError,InvalidHashError):return False

def change_password(s,u,d):
    if u.pw_hash:need(verifies(u.pw_hash,d.get('current')),'原密码不正确')
    need(d.get("password")!=d.get("current"),'请输入新密码')
    u.pw_hash=check_password(d.get('password'))
    u.must_change=False;u.version+=1;u.auth_version+=1
    trace(s,u,"修改登录密码",u.id)
    return {"id":u.id,"message":"密码已更新，旧会话及令牌已失效"}

def manage_user(s,u,d):
    require(u,'admin')
    role=choice(d.get('role'),ROLES,"角色")
    if d.get('id'):
        r=get(s,User,d['id']);check_version(r,d.get('version'))
        need(r.id!=u.id,'不能调整自己的角色，请在个人设置中修改密码')
        need(r.role!='owner' and (u.role=='owner' or r.role!='admin'),'当前角色不能修改此账号',403)
        r.version+=1;r.auth_version+=1
    else:
        username=txt(d.get("username"),"登录名",60).lower()
        need(re.fullmatch(r"[a-z][a-z0-9_.-]{1,59}",username),"登录名需以英文字母开头，至少 2 个字符")
        need(not s.scalar(select(User.id).filter_by(username=username)),'登录名已被使用',409)
        r=User(id=uid(),username=username)
        s.add(r)
    need(role!='owner' and (u.role=='owner' or role!='admin'),'当前角色不能授予此权限',403)
    r.name=txt(d.get('name'),'姓名',60)
    r.team=txt(d.get('team'),'分组',48)
    department=get(s,Department,d.get("department_id"))
    need(department.enabled,"部门已停用")
    r.department_id=department.id;r.role=role
    r.enabled=d.get("enabled",True) is True
    if d.get("password"):
        r.pw_hash=check_password(d['password']);r.must_change=True
    if not d.get("id"):need(r.pw_hash,"请为新成员设置首次登录密码")
    trace(s,u,'维护成员',r.id,r.name+' · '+ROLES[r.role]+('' if r.enabled else ' · 停用'))
    return dict(id=r.id,message="成员已保存"+("，首次登录需改密码" if d.get("password") else ""))

def manage_department(s,u,d):
    require(u,"admin")
    name=txt(d.get('name'),'部门名',64)
    if d.get("id"):
        item=get(s,Department,d['id']);check_version(item,d.get("version"));item.version+=1
    else:item=Department(id=uid());s.add(item)
    need(not s.scalar(select(Department.id).where(Department.name==name,Department.id!=item.id)),'部门名已使用')
    item.name=name
    trace(s,u,"保存部门",item.id,name)
    return dict(id=item.id,message='部门已保存')

def validate_base_url(raw, *, http_approval=None):
    url=txt(raw,"Base URL",512).rstrip("/")
    if url.endswith('/chat/completions'):url=url[:-len('/chat/completions')]
    if url.endswith('/models'):url=url[:-len('/models')]
    url=url.rstrip("/")
    try:
        parsed=urlsplit(url)
        port=parsed.port
        host=parsed.hostname
    except ValueError:raise Rule("请核对 Base URL")
    need(host and not (parsed.query or parsed.fragment or "@" in parsed.netloc or "\\" in url or '?' in url or '#' in url)
        and not re.search(r'\s|[\x00-\x1f]',url),'Base URL 只填写服务地址和路径，请勿附加密钥')
    local=host in ('localhost','127.0.0.1','::1')
    need(parsed.scheme in ('https','http') and port!=0,"请填写完整的 HTTP 或 HTTPS 地址")
    if not parsed.path:url+="/v1"
    need(len(url)<=512,"Base URL 过长")
    if parsed.scheme=="http" and not local:
        need(isinstance(http_approval,str) and http_approval==url,
            "HTTP 不加密传输。请核对完整地址并勾选允许此地址使用 HTTP，或切换到 HTTPS。")
    need(not (local and port==config.WEB_PORT),'不能将本工作区作为模型服务')
    return url

def save_provider(s,u,d):
    require(u,'admin')
    base=validate_base_url(d.get("base_url"),http_approval=d.get('http_approval'))
    name=txt(d.get("name"),"服务名称",80)
    models=d.get("models")
    need(isinstance(models,list) and 1<=len(models)<=40,'请至少填写一个模型 ID，最多 40 项')
    models=list(dict.fromkeys(txt(m,"模型 ID",160)for m in models))
    need(all(not re.search(r"\s",m) for m in models),'模型 ID 不能包含空格')
    if d.get('id'):
        p=get(s,Provider,d['id']);check_version(p,d.get('version'));p.version+=1
        if p.base_url!=base and p.key_cipher:
            need(d.get("api_key") or d.get("clear_key") is True,'更换地址后请重新输入密钥或勾选清除原密钥')
        for rule in s.scalars(select(Policy).filter_by(provider_id=p.id,mode='remote')):
            need(rule.model in models,"模型 "+rule.model+" 正在使用，请先调整分配规则")
        p.verified_at=None
    else:
        p=Provider(id=uid());s.add(p)
    need(not s.scalar(select(Provider.id).where(Provider.name==name,Provider.id!=p.id)),"服务名称已使用")
    p.name=name;p.base_url=base;p.models=models
    p.enabled=d.get("enabled",True) is True
    p.vision=d.get("vision") is True
    if d.get("api_key"):
        secret=txt(d["api_key"],"API Key",4096)
        need(secret.isascii() and secret.isprintable() and " " not in secret,"请核对密钥格式")
        p.key_cipher=encrypt(secret)
    elif d.get('clear_key') is True:p.key_cipher=""
    trace(s,u,"配置模型服务",p.id,name+(" · HTTP 明文传输" if base.startswith("http://") else ""))
    return dict(id=p.id,message="模型服务已保存")

def set_policy(s,u,d):
    require(u,"admin")
    scope=choice(d.get("scope"),("global","department","user"),"生效范围")
    sid="all" if scope=="global" else get(s,User if scope=="user" else Department,d.get("scope_id")).id
    r=s.scalar(select(Policy).filter_by(scope=scope,scope_id=sid))
    if r:
        check_version(r,d.get('version'));r.version+=1
    else:
        need(not d.get("version"),"配置已变化，请刷新后再试",409)
        r=Policy(id=uid(),scope=scope,scope_id=sid);s.add(r)
    mode=choice(d.get('mode'),('remote','off','inherit'),'使用方式')
    need(scope!='global' or mode!='inherit',"全局默认必须有明确配置")
    r.mode=mode;r.provider_id=None;r.quota=0
    if mode=='remote':
        p=get(s,Provider,d.get("provider_id"))
        need(p.enabled,'该服务已停用')
        r.model=choice(d.get("model"),p.models,"模型")
        r.provider_id=p.id
        q=d.get('quota',0)
        need(type(q)is int and 0<=q<=100000,'每日限额范围为 0 至 100000')
        r.quota=q
    else:r.model=dict(off="已停用",inherit="跟随上级")[mode]
    trace(s,u,"配置模型分配",scope+'/'+sid,r.model)
    return dict(id=r.id,message='分配已保存，下一次解析即生效')

def effective(s,u,meter=False):
    rules={(p.scope,p.scope_id):p for p in s.scalars(select(Policy).where(Policy.scope_id.in_(['all',u.department_id,u.id])))}
    for k in [('user',u.id),('department',u.department_id),('global','all')]:
        if k in rules and rules[k].mode!='inherit':r=rules[k];break
    else:raise Rule('尚未设置全局模型',503)
    p=get(s,Provider,r.provider_id) if r.provider_id else None
    info=attrs(r,"id scope mode model quota version")
    if r.mode in ('local','unconfigured'):info.update(mode='unconfigured',model='未配置模型')
    info.update(provider=p.name if p else '',vision=bool(p and p.vision),used=0,
                endpoint=urlsplit(p.base_url).netloc if p else '',provider_version=p.version if p else 0,
                plaintext=bool(p and urlsplit(p.base_url).scheme=='http' and urlsplit(p.base_url).hostname not in ('localhost','127.0.0.1','::1')))
    if p:
        if not p.enabled:info.update(mode="blocked",vision=False)
        use=s.scalar(select(Meter).filter_by(user_id=u.id,date=day(),rule_id=r.id))
        info['used']=use.calls if use else 0
        if meter:
            need(p.enabled,'该服务已停用，请联系管理员')
            need(not r.quota or info['used']<r.quota,'今日模型额度已用完，请联系管理员或手工录入',429)
            if use:use.calls+=1
            else:s.add(Meter(user_id=u.id,date=day(),rule_id=r.id,calls=1))
            info['used']+=1
    return info,p

def save_token(s,u,d):
    require(u,'agent')
    title=txt(d.get("label"),"接入名称",48)
    days=choice(d.get("days"),(1,7,30),"有效天数")
    allow=d.get("allow_draft") is True
    if allow:
        require(u,"draft")
        require(u,"order")
    value="jr2_"+secrets.token_urlsafe(40)
    t=Token(id=uid(),token_tag=sign("mcp",value),user_id=u.id,label=title,allow_draft=allow,
            expires_at=int(time.time()+days*86400),auth_version=u.auth_version)
    from . import ai_access
    scopes=d.get("scopes",[])
    need(isinstance(scopes,list) and all(isinstance(k,str) and k in ("files","shop","compute","intake","playbooks","native","accio") for k in scopes),"请核对附加授权")
    for key in scopes:
        if key=="native":
            from agent.extended_schemas import NATIVE
            need(set(NATIVE)&ai_access.allowed_tools(u),"未获云端技能授权",403,"FORBIDDEN")
        elif key=="intake":
            need("draft" in rights(u) and rights(u).intersection({"inquiry","slip"}),"无权起草运营记录",403,"FORBIDDEN")
        else:ai_access.require_flag(u,key)
    if scopes:
        ws=s.get(Workspace,"main")
        ws.options={**ws.options,"token_grants":{**ws.options.get("token_grants",{}),t.id:sorted(set(scopes))}}
    s.add(t)
    trace(s,u,'创建 MCP 令牌',t.id,"读及草稿" if allow else "只读")
    return dict(id=t.id,token=value,message="已创建令牌，请立即保存")

def revoke_token(s,u,d):
    require(u,"agent")
    t=get(s,Token,d.get("id"))
    need(t.user_id==u.id or u.role=="owner","无法撤销此令牌",403)
    t.enabled=False;t.version+=1
    trace(s,u,'撤销 MCP 令牌',t.id)
    return dict(id=t.id,message="令牌已撤销")

# Keep the event count and operator visible in the administration log.
# Business row identifiers, dates, amounts and workflow details follow the source table.
AUDIT_SOURCE={
    name:table for table,names in {
        "ads":"批量导入广告 登记广告投放 更新平台计划 作废投放或计划",
        "cash":"登记退款 登记到账 分配流水",
        "clients":"新增跟进 转派客户 线下客户建档",
        "inquiries":"登记询盘 复核询盘 更新询盘店铺",
        "approval":"审核合同调整 通过订单 退回订单",
        "daily":"重新提交订单 登记订单",
        "budgets":"更新月度预算","plans":"设置销售目标",
        "slips":"补充成交报单 登记成交报单",
        "contracts":"更新首复购分类 补充成交资料 人工核对成交 成交关联询盘 运营核对成交",
        "drafts":"保存草稿修改 解析为草稿 放弃草稿 确认录入",
    }.items() for name in names.split()
}

# Present historical event names alongside current ones without rewriting the audit log.
_EVENT_LABELS={"发起 Accio 登录":"发起平台登录","完成 Accio 登录":"完成平台登录",
               "核对 Accio 操作":"核对平台操作","Accio 实查":"查询店铺数据",
               "导出 Accio 实查":"导出店铺数据","更新 Accio 技能":"更新扩展技能"}

def settings(s,u):
    result=dict(providers=[],rules=[],usage=[],audit=[],tokens=[])
    if "admin" in rights(u):
        result["providers"]=[attrs(p,'id version name base_url models enabled vision verified_at')|{"has_key":bool(p.key_cipher)} for p in s.scalars(select(Provider))]
        result["rules"]=[attrs(r,'id version scope scope_id mode model quota provider_id')for r in s.scalars(select(Policy))]
        for rule in result["rules"]:
            if rule["mode"] in ("local","unconfigured"):rule.update(mode="unconfigured",model="未配置模型")
        result["usage"]=[attrs(m,"user_id rule_id calls date") for m in s.scalars(select(Meter).where(Meter.date==day()))]
        records=select(Audit).order_by(Audit.at.desc(),Audit.id.desc()).limit(300)
        levels=access(u)
        for i in s.scalars(records):
            item=attrs(i,"id event at actor_id target detail")
            item["event"]=_EVENT_LABELS.get(i.event,i.event)
            source=AUDIT_SOURCE.get(i.event)
            if levels.get(source)=="hidden" or (i.event=='查看联系电话' and "hidden" in (levels["clients"],levels["inquiries"])):
                item.update(target="",detail="")
            result["audit"].append(item)
    if 'agent' in rights(u):
        result["tokens"]=[attrs(t,"id label allow_draft created_at expires_at enabled")|dict(scopes=s.get(Workspace,"main").options.get("token_grants",{}).get(t.id,[])) for t in s.scalars(
            select(Token).where(Token.user_id==u.id,Token.auth_version==u.auth_version).order_by(Token.created_at.desc()))]
    return result