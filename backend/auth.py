"""Separate public and private sessions. All sessions and used launch tickets expire."""
from __future__ import annotations
import secrets,time,hmac,re
from threading import RLock
from fastapi import Request
from sqlalchemy import select
from .core import *
from .models import User,Workspace
from .config import sign
from .admin import verifies
from . import db,config,public_edge

COOKIE="junru"+str(config.WEB_PORT)
EDGE_COOKIE="__Host-junru"

def cookie_name(req):return EDGE_COOKIE if public_edge.public(req) else COOKIE

def cookie_val(req):return req.cookies.get(cookie_name(req))

def session_key(req):return (public_edge.public(req),cookie_val(req))

def cookie_opts(req):
    secure=public_edge.public(req)
    return dict(httponly=True,samesite="strict",path="/" if secure else "/api",secure=secure)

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
    with _lock:_sessions.pop(session_key(req),None)
    res.delete_cookie(cookie_name(req),**cookie_opts(req))

def grant_stamp(ws,u):
    epochs=ws.options.get("browser_grants",{})
    return (epochs.get("role:"+u.role,0),epochs.get("user:"+u.id,0))

def invalidate_grants(s,ws,req,u):
    """Advance only edited grants, within the same transaction as the policy."""
    affected=s.info.get("changed_grants",())
    if not affected:return None
    before=grant_stamp(ws,u)
    epochs={**ws.options.get("browser_grants",{}),**{k:ws.revision+1 for k in affected}}
    ws.options={**ws.options,"browser_grants":epochs}
    after=grant_stamp(ws,u)
    if after!=before:return session_key(req),u.id,u.auth_version,before,after

def acknowledge_grants(req,res,u,change):
    # Keep the administrator's initiating browser usable with the new grants.
    # Never resurrect a logged-out cookie or update a different device.
    if not change:return
    key,actor,version,before,after=change
    with _lock:
        current=_sessions.get(key)
        if current and current[:2]==(actor,version) and current[3]==before:
            establish(req,res,u,after)

def establish(req,res,u,stamp):
    now=time.time();cookie=secrets.token_urlsafe(36)
    with _lock:
        for k in list(_sessions):
            if _sessions[k][2]<now:del _sessions[k]
        _sessions.pop(session_key(req),None)
        _sessions[public_edge.public(req),cookie]=(u.id,u.auth_version,now+TTL,stamp)
    res.set_cookie(cookie_name(req),cookie,max_age=TTL,**cookie_opts(req))
    return dict(id=u.id,must_change=public_edge.password_due(req,u))

def current(req,s,allow_change=False):
    with _lock:data=_sessions.get(session_key(req))
    need(data and time.time()<=data[2],'请登录后继续',401,'UNAUTHENTICATED')
    u=s.get(User,data[0])
    need(u and u.enabled and u.auth_version==data[1],"登录状态已改变，请重新登录",401,'UNAUTHENTICATED')
    need(data[3]==grant_stamp(s.get(Workspace,"main"),u),"权限已更新，请重新登录",401,"UNAUTHENTICATED")
    need(allow_change or not public_edge.password_due(req,u),'请先更新首次登录密码',428,'NEW_PASSWORD')
    return u

def authenticate(s,payload):
    username=txt(payload.get('username'),'登录名',60).lower()
    now=time.time()
    with _lock:
        need(len(_failures)<2000 or username in _failures or any(x and x[-1]<now-180 for x in _failures.values()),'尝试过多，请稍后再试',429)
        for k in list(_failures):
            if _failures[k] and _failures[k][-1]<now-180:del _failures[k]
        bad=[t for t in _failures.get(username,[]) if t>now-120]
        need(len(bad)<6,'尝试过多，请稍后再试',429)
        _failures[username]=bad+[now]
    u=s.scalar(select(User).filter_by(username=username))
    need(u and u.enabled and verifies(u.pw_hash,payload.get('password')),"登录名或密码不正确，或账号未开通",401)
    with _lock:_failures.pop(username,None)
    return u
