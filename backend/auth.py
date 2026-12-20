"""Single-process loopback login. All sessions and used launch tickets expire."""
from __future__ import annotations
import secrets,time,hmac,re
from threading import RLock
from fastapi import Request
from sqlalchemy import select
from .core import *
from .models import User
from .config import sign
from .admin import verifies
from . import db,config

COOKIE="junru"+str(config.WEB_PORT)
TTL=12*3600
_lock=RLock()
_sessions={}
_used={}
_failures={}

def issue_ticket():
    body=str(int(time.time()))+"."+secrets.token_urlsafe(28)
    return body+"."+sign("launch",body)

def consume(ticket):
    need(isinstance(ticket,str) and re.fullmatch(r'\d{10}\.[\w-]{35,40}\.[0-9a-f]{64}',ticket,re.ASCII),'启动凭证无效，请重新双击打开君如',401)
    now=time.time()
    body,tag=ticket.rsplit('.',1)
    need(hmac.compare_digest(tag,sign("launch",body)) and -2<=now-int(body.split('.')[0])<=65,
        '启动凭证已过期，请重新双击打开君如',401)
    with _lock:
        for t in list(_used):
            if now>_used[t]:del _used[t]
        need(tag not in _used,'启动凭证已使用，请重新双击打开君如',401)
        _used[tag]=now+75

def logout(req,res):
    with _lock:_sessions.pop(req.cookies.get(COOKIE),None)
    res.delete_cookie(COOKIE,httponly=True,samesite="strict",path="/api")

def establish(req,res,u):
    now=time.time();cookie=secrets.token_urlsafe(36)
    with _lock:
        for k in list(_sessions):
            if _sessions[k][2]<now:del _sessions[k]
        _sessions.pop(req.cookies.get(COOKIE),None)
        _sessions[cookie]=(u.id,u.auth_version,now+TTL)
    res.set_cookie(COOKIE,cookie,max_age=TTL,httponly=True,samesite="strict",path="/api")
    return dict(id=u.id,must_change=u.must_change)

def current(req,s,allow_change=False):
    with _lock:data=_sessions.get(req.cookies.get(COOKIE))
    need(data and time.time()<=data[2],'请登录后继续',401,'UNAUTHENTICATED')
    u=s.get(User,data[0])
    need(u and u.enabled and u.auth_version==data[1],"登录状态已改变，请重新登录",401,'UNAUTHENTICATED')
    need(not u.must_change or allow_change,'请先更新首次登录密码',428,'NEW_PASSWORD')
    return u

def authenticate(s,payload):
    username=txt(payload.get('username'),'登录名',60).lower()
    now=time.time()
    with _lock:
        for k in list(_failures):
            if _failures[k] and _failures[k][-1]<now-180:del _failures[k]
        bad=[t for t in _failures.get(username,[]) if t>now-120]
        need(len(bad)<6,'尝试过多，请稍后再试',429)
        _failures[username]=bad+[now]
    u=s.scalar(select(User).filter_by(username=username))
    need(u and u.enabled and verifies(u.pw_hash,payload.get('password')),"登录名或密码不正确，或账号未开通",401)
    with _lock:_failures.pop(username,None)
    return u
