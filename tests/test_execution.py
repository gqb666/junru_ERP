"""Real graph, metered synthetic responses and fixed local subprocess fixtures only."""
import json
import subprocess
import sys
import pytest

from backend import agent_runtime as runtime, cloud
from backend.core import Rule
from test_agent import provider,fn,ask
from test_agent_space import AGENT,save
from test_commerce import platform
from test_store_analytics import allow3
from test_shop_agent import shop

RUN="print(99 * 182 * 999)"


@pytest.mark.parametrize("shop_mode,custom",[(False,False),(False,True),(True,False),(True,True)])
def test_no_claim_without_execution(web,provider,platform,monkeypatch,shop_mode,custom):
    allow3(web)
    calls=[]
    def execute(job):
        calls.append(job)
        assert job["code"]==RUN
        return dict(stdout=subprocess.check_output([sys.executable,"-IBS","-c",RUN]).decode(),engine="cloud-python")
    monkeypatch.setattr(cloud,"request",execute)
    opts=dict(profile=save(web,AGENT|dict(channel="agent1688" if shop_mode else "chat"))["id"]) if custom else {}
    provider.reply("这是猜的 17999982。")
    provider.reply(fn(runtime.PLAN,items=[dict(title="核对乘积",proof="compute")]),fn(runtime.SCRIPT,code=RUN))
    provider.reply("运行结果为 17999982。")
    out=(shop if shop_mode else ask)(web,"请用python计算99x182x999",**opts)
    assert out["type"]=="done" and not out.get("incomplete"),out["events"][-2:]
    assert runtime.SCRIPT in provider.tools(0) and "实际执行回执" in str(provider.requests[1])
    assert provider.facts()[-1]["data"]["stdout"].strip()=="17999982" and len(calls)==1
    assert all(i["done"] for i in out["plan"]) and len(out["plan"])==1
    assert "猜的" not in str(out["events"]) and RUN not in str(out["events"])
    plan=next(s for s in out["steps"] if s.get("tool")==runtime.PLAN)
    assert plan["plan"]==[dict(title="核对乘积",done=True)]
    assert not platform.calls


def test_unfinished_is_saved_truthfully(web,provider):
    provider.reply("已执行，得到 99。")
    provider.reply("已执行，得到 99。")
    out=ask(web,"帮我用 Python 计算 9*11")
    assert "已执行" not in out["body"] and out["incomplete"]=="运行 Python"
    assert out["steps"][-1]["incomplete"]
    msg=web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]
    assert msg["incomplete"]=="运行 Python" and msg["plan"][0]["done"] is False


def test_plan_uses_actual_tool_receipts_and_repair(web,provider,monkeypatch):
    calls=[]
    def run(job):
        calls.append(job)
        if job["code"]=="bad":raise Rule("第 1 行错误",422,"JOB_FAILED")
        return dict(stdout="6",engine="cloud-python")
    monkeypatch.setattr(cloud,"request",run)
    provider.reply(fn(runtime.PLAN,items=[dict(title="查回款",proof="tool",tool="cash_summary"),
                     dict(title="运行分析",proof="compute")]),fn("cash_summary",month="2027-09"))
    provider.reply(fn(runtime.SCRIPT,code="bad",source="results"))
    provider.reply(fn(runtime.SCRIPT,code="print(6)",source="results"))
    provider.reply("处理完成。")
    out=ask(web,"请核对九月回款后运行脚本")
    assert len(calls)==2 and calls[0]["data"]==calls[1]["data"]
    assert calls[0]["data"][0]["tool"]=="cash_summary"
    assert all(p["done"] for p in out["plan"])
    assert any(s.get("recovered") for s in out["steps"])
    assert "第 1 行错误" in str(provider.requests[2])


def test_explicit_sample_only_and_missing_permission(web,provider,platform):
    provider.reply("print(1)")
    assert "plan" not in ask(web,"用 Python 计算的示例代码，不用执行")
    web.use("P01")
    provider.reply("成功运行 10。")
    out=ask(web,"用python计算5+5")
    assert "未开放" in out["body"] and runtime.SCRIPT not in provider.tools()
    assert not platform.calls
