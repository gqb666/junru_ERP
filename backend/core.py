"""Shared policies, validation, audit and strongly typed amounts."""
from __future__ import annotations
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from unicodedata import normalize
from sqlalchemy import select
from .models import Audit,User,Workspace
from .config import sign,encrypt, decrypt
from .permissions import access,rights

CST=timezone(timedelta(hours=8))
ROLES={"owner":"超级管理员","admin":"系统管理员","manager":"管理层","leader":"销售组长","sales":"销售","ops":"运营","finance":"财务"}
PRODUCTS=("方形","圆形","管道","外购")
CHANNELS=("1688","百度","抖音","小红书","微信推广","其他推广渠道")
ORDER_CHANNELS=CHANNELS+("线下开发","待定")
BUCKETS=("预算客户","非预算客户","待评估")
STAGES=("待接收","待跟进","已联系","已报价","持续跟进","已签约","暂停跟进")

class Rule(Exception):
    def __init__(self,message,status=422,code="INVALID_ARGUMENT",raw=None):
        self.message,self.status,self.code=message,status,code
        # Optional unmodified tool/interface output for the model to inspect.
        # Error codes are only an index; callers must not hide raw evidence.
        self.raw=raw
        super().__init__(message)

def need(cond,why,status=422,code="INVALID_ARGUMENT"):
    if not cond:raise Rule(why,status,code)

def require(u,action):
    need(action in rights(u),"当前账号没有该操作权限",403,"FORBIDDEN")

def in_team(u,owner,team):
    return u.role in ('owner','manager','finance','admin','ops') or u.id==owner or u.role=='leader' and u.team==team

def visible_inquiry(u,i):
    return i.created_by==u.id if u.role=="ops" else in_team(u,i.owner_id,i.team)

def can_sell(u):
    return u.enabled and u.role in ('sales','leader','owner')

def day():
    return datetime.now(CST).date().isoformat()

def norm(t):return normalize("NFKC",str(t or "")).strip()

def txt(x,name,n=120,required=True):
    need(isinstance(x,(str,type(None))),name+"请使用文本")
    v=str(x or '').strip()
    need(not required or v,"请填写"+name)
    need(len(v)<=n and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]",v),name+"过长或含无效字符")
    return v

def choice(x,items,name):
    need(x in items,"请选择正确的"+name)
    return x

def datestr(value,name="日期"):
    try:
        s=date.fromisoformat(value)
        if s.isoformat()!=value or not 1990<=s.year<=2199:raise ValueError
        return value
    except (ValueError,TypeError):
        raise Rule("请核对"+name+"，应为年-月-日")

def period(value):
    datestr(str(value)+"-01","统计月份")
    return value

def cents(v,label="金额",zero=True):
    raw="0" if type(v) in (int,float) and v==0 else norm(v)
    if re.match(r"^\d{1,3}(,\d{3})+(\.\d{1,2})?$",raw):raw=raw.replace(",","")
    need(re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?",raw),f"{label}应为非负数字，最多两位小数")
    value=int(Decimal(raw)*100)
    need(zero or value>0,label+"必须大于零")
    return value

def money(c):return None if c is None else f"{Decimal(c)/100:.2f}"

def ratio(v,t):
    return None if not t else str((Decimal(v)/t).quantize(Decimal(".000001"),rounding=ROUND_HALF_UP))

def normalize_phone(v):
    phone=txt(v,"联系电话",38,False)
    if not phone:return ("","","")
    digits=re.sub(r'[\s\-\(\)（）+]','',norm(phone))
    need(re.fullmatch(r"\d{5,24}",digits),"请核对电话号码或暂时留空")
    if digits.startswith("86") and len(digits)==13:digits=digits[2:]
    return encrypt(phone),sign("phone",digits),digits[:3]+"****"+digits[-4:] if len(digits)>=9 else "***"+digits[-3:]

def trace(s,u,what,target="",detail="",request_id=""):
    s.add(Audit(actor_id=u.id if isinstance(u,User) else str(u),event=what,target=str(target)[:128],
        detail=str(detail)[:250],trace=request_id[:48]))

def check_version(obj,v):
    need(obj is not None,"找不到该记录",404,"NOT_FOUND")
    need(type(v)is int and obj.version==v,"此记录已被更新，请刷新后再确认",409,"STALE_VERSION")

def only(data,names):
    need(isinstance(data,dict) and not set(data)-set(names),"包含不可写入的字段，请检查输入")

def get(s,t,id_):
    x=s.get(t,id_) if isinstance(id_,str) and id_ else None
    need(x is not None,"找不到此记录，请刷新后再试",404,"NOT_FOUND")
    return x
