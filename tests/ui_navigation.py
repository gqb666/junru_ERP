"""Use a real browser to check a single workspace across chat, tools and ERP."""
import asyncio
import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
import uvicorn
from backend import artifacts
from backend.models import User
from backend import db, config, auth, chat_model
from backend.app import app, UI_ORIGIN
from test_agent import ask, fn, provider
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3
from test_agent_space import save, AGENT, SKILL, SPEC, global_mcp, service


def test_walk(web, provider, platform, service, monkeypatch, tmp_path):
    assert db.engine.dialect.name == "sqlite" and not db.use_mysql()
    allow3(web)
    global_mcp(web)
    weekly = save(web, SKILL | dict(description="按项目梳理交付进度、风险和下周计划。"))
    save(web, SKILL | dict(name="售前资料核对",description="整理产品规格、用途和交付要求。"))
    assistant = save(web, AGENT | dict(name="客服问答助手", description="结合产品手册回答规格、选型和安装问题。",content="按产品手册回答用户的问题。"))
    reviewer = save(web, AGENT | dict(name="合同复核助手", description="查找合同中约定的交货时间、回款节点和风险。",content="根据授权资料协助审阅合同。",skills=[weekly["id"]]))
    group = [
        (ask, "", "十二月跨部门工作安排", "已核对日程。"),
        (ask, "", "发货清单与备货数量", "请复核清单。"),
        (shop, "", "比较三店近七天投放", "模拟报表已核对。"),
        (shop, "", "整理询盘买家明细", "核对口径为店内去重。"),
        (ask, assistant["id"], "保温管规格怎么选", "先确认保温厚度。"),
        (ask, assistant["id"], "询问现场安装服务", "按现场条件核对报价。"),
        (ask, reviewer["id"], "核对交货时间与回款节点", "合同约定分两批交货。首批签收后 7 天支付第二笔货款。"),
        (ask, "", "本周待办和交付时间", "先确认周三的交付安排。"),
    ]
    ids = []
    for send, profile, question, answer in group:
        provider.reply(answer)
        ids.append(send(web, question, profile=profile)["thread_id"])
    web.post("chat/conversations/pin", dict(id=ids[-1], channel="chat", pinned=True))

    with db.Session() as session:
        owner = session.get(User, "U0")
        artifacts.save(owner, "交货计划.md", "第二批在月底前发出。".encode(), source="program")
        artifacts.save(owner, "报价明细.csv", "地区,数量\n华东,8\n".encode(), source="program")

    async def model(p, m, messages, tools=None, streaming=True):
        if "生成交付页" in str(messages[-1].get("content", "")) and messages[-1]["role"]=="user":
            assert "1688-common-html-report-generator" in messages[0]["content"]
            yield fn("load_skill", id="1688-common-html-report-generator")
            return
        if messages[-1]["role"]=="tool":
            assert json.loads(messages[-1]["content"])["success"]
            yield "text", "已加载所选技能。"
            return
        text = next(v["content"] for v in reversed(messages) if v["role"]=="user")
        if "等候" in str(text):
            yield "progress", "核对本周排期"
            await asyncio.sleep(4.2)
        yield "text", "已接续原会话，排期已核对。"
    monkeypatch.setattr(chat_model, "stream", model)
    server = uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=config.WEB_PORT,lifespan="off",
                                          log_level="error",access_log=False))
    folder = Path(os.environ.get("JUNRU_EVIDENCE", str(tmp_path/"captures")))
    folder.mkdir(parents=True,exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",config.WEB_PORT))
        thread = threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            for _ in range(300):
                if server.started:
                    break
                time.sleep(.01)
            assert server.started
            fixture=dict(origin=UI_ORIGIN,ticket=auth.issue_ticket(),output=str(folder),assistant=assistant["id"],reviewer=reviewer["id"],ids=ids)
            result=subprocess.run(["node",str(Path(__file__).with_suffix(".cjs"))],
                                  input=json.dumps(fixture).encode(),timeout=180)
            assert result.returncode==0
            assert not service
            assert not platform.calls
        finally:
            server.should_exit=True
            thread.join(10)
