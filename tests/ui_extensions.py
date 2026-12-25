"""Opt-in local Chrome flow. Uses disposable SQLite, fixture documents and a scripted model."""
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from zipfile import ZipFile

import uvicorn

from backend import auth, chat_model, config, db
from backend.app import app, UI_ORIGIN
from test_agent import fn, provider
from test_agent_space import service
from test_office_skills import PRESENTATION
from test_skill_packages import sample, zipped


def test_extensions(web, provider, service, monkeypatch, tmp_path):
    assert not db.use_mysql() and db.engine.dialect.name == "sqlite"
    directory = tmp_path / "交付指南"
    directory.mkdir()
    (directory / "操作步骤.md").write_text("# 交期追踪\n按交付日期排序，列出本周待办。", "utf8")
    (directory / "交期参考.txt").write_text("承诺日期以已签合同为准。", "utf8")
    archive = tmp_path / "合约包.zip"
    archive.write_bytes(zipped(sample() + [("另一个技能/SKILL.md", b"# Notes\nWeekly notes")]))
    async def model(p, model, messages, tools=None, streaming=True):
        prompt = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        facts = []
        for message in reversed(messages):
            if message["role"] == "user":
                break
            if message["role"] == "tool":
                facts.append(json.loads(message["content"]))
        if facts:
            assert all(f["success"] for f in facts)
        if "制作周报" in prompt:
            if facts:
                yield "text", "已生成演示文稿。"
            else:
                yield fn("create_presentation", **PRESENTATION)
        elif "添加服务" in prompt:
            if not facts:
                yield "call", dict(name="add_mcp", arguments=dict(name="项目资料服务", url="https://example.org/mcp"))
            elif len(facts) == 1:
                tool = next(t["function"]["name"] for t in tools if t["function"]["name"].endswith("_query_project"))
                yield fn(tool, title="交期")
            else:
                yield "text", "已添加服务并读取模拟项目。"
        else:
            if not facts:
                yield fn("import_skill", markdown="# 交货提醒\n检查下周即将交付的项目。")
            else:
                yield "text", "已导入交货提醒。"
    monkeypatch.setattr(chat_model, "stream", model)
    out = Path(os.getenv("JUNRU_EVIDENCE", str(tmp_path / "screens")))
    out.mkdir(parents=True, exist_ok=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=config.WEB_PORT,
                                           lifespan="off", log_level="error", access_log=False))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", config.WEB_PORT))
        thread = threading.Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(300):
                if server.started:
                    break
                time.sleep(.01)
            assert server.started
            fixture = dict(origin=UI_ORIGIN, ticket=auth.issue_ticket(), output=str(out),
                           archive=str(archive), directory=str(directory))
            result = subprocess.run(["node", str(Path(__file__).with_suffix(".cjs"))],
                                    input=json.dumps(fixture).encode(), timeout=180)
            assert result.returncode == 0
            with ZipFile(out / "bundle.zip") as package:
                assert "合同核对与验收" in package.read("SKILL.md").decode()
                assert package.read("resources/logo.png") == bytes(range(256))
            assert len(service) == 1 and service[0][-1]["title"] == "交期"
            assert {item["name"] for item in web.state()["personal"]} >= {
                "交货提醒", "交期追踪", "项目资料服务", "合同核对与验收"}
        finally:
            server.should_exit = True
            thread.join(10)
