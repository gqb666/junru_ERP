"""Refresh only the user's existing localhost Netcatty connection. No pasted text is logged."""
import asyncio
import json
import os
from pathlib import Path
import queue
import re
import sys
import threading
import secrets
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import config,cloud

def parse(value):
    value=value.strip()
    port=None
    if value.startswith("{"):
        d=json.loads(value)
        services=d.get("mcpServers",d)
        if "url" in services:service=services
        else:
            options=[s for name,s in services.items() if "netcatty" in name.casefold() and isinstance(s,dict) and "url" in s]
            if len(options)!=1:raise ValueError()
            service=options[0]
        match=re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):(\d{2,5})/mcp/?",service["url"],re.I)
        if not match:raise ValueError()
        port=int(match[1])
        if not 1024<=port<=65535:raise ValueError()
        value=next(v for k,v in service["headers"].items() if k.lower()=="authorization")
    value=re.sub(r"^Bearer\s+","",value,flags=re.I)
    if not re.fullmatch(r"[a-zA-Z0-9._~+/=-]{24,1024}",value):raise ValueError()
    return value,port

def verify_update(raw):
    key,port=parse(raw)
    path=config.HOME/cloud.PROFILE
    current=config.read_secret(path)
    profile={**current,"bearer":key,"port":port or current["port"]}
    res=asyncio.run(asyncio.wait_for(cloud.exchange(b'{"action":"health"}',profile),65))
    if res.get("ok") is not True or not (res.get("compute") or res.get("version")==1 and res.get("image")):raise RuntimeError()
    stage=path.with_name("worker-"+secrets.token_hex(12)+".protected")
    try:
        config.write_private(stage,config.serialize(profile).encode("utf-8"))
        if config.read_secret(path)!=current:raise RuntimeError()
        os.replace(stage,path)
    finally:stage.unlink(missing_ok=True)

def dialog():
    import tkinter as tk
    from tkinter import ttk
    win=tk.Tk()
    win.title("君如协同 · 重新连接 Netcatty")
    win.resizable(False,False)
    win.configure(bg="white")
    frame=tk.Frame(win,bg="white",padx=26,pady=24)
    frame.pack(fill="both",expand=True)
    def label(s,size=10,weight="normal"):
        w=tk.Label(frame,text=s,anchor="w",font=("Microsoft YaHei UI",size,weight),fg="#244758",bg="white",justify="left")
        w.pack(fill="x",pady=(0,10));return w
    label("连接公司云端",15,"bold")
    label("在 Netcatty 设置中打开「外部 MCP」，复制 HTTP 配置。\n把配置粘贴到下方。验证服务器成功后才会替换旧配置。")
    field=ttk.Entry(frame,show="●",width=60,font=("Microsoft YaHei UI",10))
    field.pack(ipady=6,pady=(0,14));field.focus_set()
    status=label("仅在本机验证和加密保存，不发送到聊天或模型。",9)
    events=queue.SimpleQueue()
    def update(raw):
        try:
            verify_update(raw)
            events.put("ok")
        except (ValueError,KeyError,AttributeError,StopIteration,TypeError):
            events.put("请确认复制的是 Netcatty 的 HTTP 配置。")
        except Exception:
            events.put("验证未成功。请检查 Netcatty 的连接和云主机授权。")
    def poll():
        if events.empty():win.after(180,poll);return
        msg=events.get()
        if msg=="ok":
            status.config(text="已连接公司云端，可以关闭窗口。",fg="#08796a")
            action.config(text="完成",state="normal",command=win.destroy)
            win.unbind("<Return>")
        else:
            field.config(state="normal");field.focus_set()
            status.config(text=msg,fg="#9d4300");action.config(text="重新验证",state="normal")
    def submit(*args):
        if action["state"]=="disabled":return
        raw=field.get();field.delete(0,"end")
        field.config(state="disabled");action.config(state="disabled",text="正在验证…")
        status.config(text="请在 Netcatty 中确认本次连接。")
        threading.Thread(target=update,args=(raw,),daemon=True).start()
        win.after(200,poll)
    action=tk.Button(frame,text="验证并保存",command=submit,bg="#007f71",fg="white",relief="flat",
                     font=("Microsoft YaHei UI",10,"bold"),padx=20,pady=6)
    action.pack(anchor="e")
    win.bind("<Return>",submit);win.mainloop()

if __name__=="__main__" and sys.platform=="win32":dialog()
