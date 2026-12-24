"""Opt-in observation harness. Uses real SSE, a synthetic ledger and scripted model choices.

Run with .venv/Scripts/python -B -m pytest -q -p no:cacheprovider -s tests/agent_observations.py
The JSON output contains only measurements and test IDs. Never point this at a live server.
"""
import asyncio
from contextlib import aclosing
from io import BytesIO
import json
import random
import time
import subprocess
import sys
from types import SimpleNamespace

from openpyxl import load_workbook
import pytest

from backend import auth, chat, cloud, db, programs
from backend.app import BUILD
from backend.models import uid
from test_agent import fn, provider
from test_chat_uploads import upload

QUESTIONS = {
    "greeting": ("你好。", "早上好。", "Hello!"),
    "ledger": ("核对九月实收。", "九月到账算一下。", "Check September receipts."),
    "compare": ("同时核对九月订单与实收。","签约、到账一起对。","Compare sales and receipts for September."),
    "document": ("核对两份资料里的交付约定。","比较发运和验收约定。","Compare both delivery notes."),
    "script": ("计算每组数量并交付表格。","合并物料数量，给我表格。","Calculate quantities and deliver a workbook."),
}


def fixed_worker(job):
    # Keep the runner identical across releases, including the Windows I/O encoding.
    assert job["entry"] == "program" and job["code"] == programs.RUNTIME
    runnable = "import json,sys\ndata=json.load(sys.stdin)\n" + programs.RUNTIME
    proc = subprocess.run([sys.executable, "-IBS", "-X", "utf8", "-c", runnable],
                          input=json.dumps(job["data"]).encode(), capture_output=True,
                          timeout=8, check=True)
    return dict(stdout=proc.stdout.decode("utf8"), engine="cloud-python")


def cases():
    seq = [(task, i) for task, prompts in QUESTIONS.items() for i in range(len(prompts))]
    random.Random(440).shuffle(seq)
    return seq


def plan(task, provider):
    if task=="ledger":
        provider.reply(fn("cash_summary", month="2027-09"))
    elif task=="compare":
        provider.reply(fn("sales_summary", month="2027-09"), fn("cash_summary", month="2027-09"))
    elif task=="document":
        provider.reply(fn("read_file", attachment=1),fn("read_file", attachment=2))
    elif task=="script":
        code = """total = {}
for key, n in data:
    total[key] = total.get(key, 0) + n
emit_workbook('数量.xlsx', [dict(title='数量', columns=['型号','数量'], rows=sorted(total.items()))])"""
        provider.reply(fn("execute_script", code=code, data_json='[["A",3],["B",9],["A",5]]'))
    provider.reply("本地模拟答复。")


@pytest.mark.parametrize("task,variation", cases())
def test_observe_agent_delivery(web, provider, task, variation, monkeypatch):
    assert not db.use_mysql()
    monkeypatch.setattr(cloud, "request", fixed_worker)
    plan(task, provider)
    request = SimpleNamespace(cookies={auth.COOKIE:web.c.cookies[auth.COOKIE]})
    policy = web.state()["model"]
    values = dict(month="2027-09", text=QUESTIONS[task][variation], key=uid(),
                  policy=[policy["id"],policy["version"],policy["provider_version"]])
    if task=="document":
        values["file_ids"] = [upload(web,"发运.md","签约后五个工作日。"),upload(web,"验收.md","到货后两日。")]
    observation = dict(task=task, variant=variation+1, actor="U0", version=BUILD, provider="scripted",
                       first_progress_ms=None, first_result_ms=None, first_text_ms=None, file_ms=None,
                       finished_ms=None, error=None, inference_cost=None)
    started = time.perf_counter()
    with db.Session() as session:
        turn = chat.prepare(session, request, values)

    async def exercise():
        last = {}
        async with aclosing(chat.generate(turn)) as stream:
            async for raw in stream:
                elapsed = round((time.perf_counter()-started)*1000,2)
                last = json.loads(raw[5:])
                step = last.get("step", {})
                if step and observation["first_progress_ms"] is None:
                    observation["first_progress_ms"] = elapsed
                if step.get("tool") and step["status"]=="done" and observation["first_result_ms"] is None:
                    observation["first_result_ms"] = elapsed
                if last["type"]=="delta" and observation["first_text_ms"] is None:
                    observation["first_text_ms"] = elapsed
                if last["type"]=="done" and any(s.get("file_id") for s in last.get("sources", [])):
                    observation["file_ms"] = elapsed
                if last["type"]=="error":
                    observation["error"] = "stream"
        return last

    response = asyncio.run(exercise())
    observation.update(finished_ms=round((time.perf_counter()-started)*1000,2),
                       model_requests=len(provider.requests),
                       tool_calls=sum(bool(step.get("tool")) for step in response.get("steps", ())),
                       request_bytes=sum(len(json.dumps(r,ensure_ascii=False,separators=(",",":")).encode())
                                         for r in provider.requests))
    if task == "script" and not observation["file_ms"]:
        observation["error"] = next((r.get("error_code") or "TOOL_FAILED" for r in provider.facts()
                                     if not r["success"]), "MISSING_FILE")
    print("OBSERVATION",json.dumps(observation, sort_keys=True))
    assert response["type"]=="done" and not response.get("incomplete")
    assert not provider.outputs
    if task=="script":
        files = [s for s in response["sources"] if s.get("file_id")]
        assert len(files)==1
        raw = web.c.get("/api/work/files/"+files[0]["file_id"]).raise_for_status().content
        wb = load_workbook(BytesIO(raw),data_only=True)
        try:
            assert list(wb.active.values)[3:] == [("A",8),("B",9)]
        finally:
            wb.close()
    elif task=="document":
        assert [r["data"]["text"] for r in provider.facts()]==["签约后五个工作日。","到货后两日。"]
    elif task=="greeting":
        assert observation["model_requests"]==1 and not observation["tool_calls"]
    else:
        tool_names={r["tool"] for r in provider.facts() if r["success"]}
        assert tool_names==({"sales_summary","cash_summary"} if task=="compare" else {"cash_summary"})
