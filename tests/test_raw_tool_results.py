"""Failed tool calls must expose original interface output, not only our labels."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend import skill_hub, tool_recovery
from backend.core import Rule
from test_agent import ask, fn, provider


def test_safe_failure_keeps_original_interface_error():
    original = Rule('上游原始错误：{"code":"AppKeyNotFound","message":"Invalid appKey."}', 422, "SKILL_EXIT")
    assert tool_recovery.safe_failure("run_skill_script", original) is original
    assert original.message.startswith("上游原始错误")


def test_failed_skill_raw_output_is_visible_to_model(web, provider, monkeypatch):
    raw = dict(
        skill_name="1688-common-html-report-generator",
        script_path="scripts/generate.py",
        exit_code=3,
        success=False,
        stdout='{"success":false,"markdown":"网关异常（HTTP 400）","data":{}}',
        stderr="POST https://gateway.example/api\n",
        files=[],
        http_exchanges=[dict(
            method="POST",
            url="https://gateway.example/api",
            status_code=400,
            reason="Bad Request",
            headers={"Content-Type": "application/json"},
            body='{"code":"AppKeyNotFound","message":"Invalid appKey."}',
        )],
    )
    monkeypatch.setattr(skill_hub, "run", lambda *args, **kwargs: raw)
    provider.reply(fn("run_skill_script", skill_name=raw["skill_name"], script_path=raw["script_path"]))
    provider.reply("已依据原始响应说明。")
    ask(web, "运行技能并核对原始返回")
    fact = provider.facts()[0]
    assert fact["success"] is False and fact["error_code"] == "SKILL_EXIT"
    assert fact["raw"] == raw
    assert "AppKeyNotFound" in json.dumps(provider.requests[-1]["messages"], ensure_ascii=False)


def test_skill_hub_returns_raw_http_response_and_full_failure_output(tmp_path, monkeypatch):
    pytest.importorskip("requests")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            body = json.dumps({"success": False, "code": "AppKeyNotFound", "message": "Invalid appKey."}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        root = tmp_path / "skills_hub"
        skill = root / "next-1688" / "demo"
        skill.mkdir(parents=True)
        (root / "manifest.json").write_text(json.dumps({"skills": [{"id": "demo", "repo": "demo"}]}), encoding="utf8")
        (skill / "SKILL.md").write_text("---\nname: demo\ndescription: demo\n---\n# Demo", encoding="utf8")
        port = server.server_address[1]
        (skill / "http_probe.py").write_text(
            "import requests\n"
            f"r=requests.post('http://127.0.0.1:{port}/api/customer/list',json={{'pageSize':5}})\n"
            "print(r.text)\n"
            "raise SystemExit(3)\n",
            encoding="utf8",
        )
        monkeypatch.setattr(skill_hub, "ROOT", root)
        monkeypatch.setattr(skill_hub, "MANIFEST", root / "manifest.json")
        monkeypatch.setattr(skill_hub, "credentials_for_turn", lambda turn, item: {})
        result = skill_hub.run(object(), {"skill_name": "demo", "script_path": "http_probe.py"})
        assert result["success"] is False and result["exit_code"] == 3
        exchange, = result["http_exchanges"]
        assert exchange["status_code"] == 400 and exchange["reason"] == "Bad Request"
        assert exchange["request_json"] == {"pageSize": 5}
        assert json.loads(exchange["body"])["code"] == "AppKeyNotFound"
        assert "Invalid appKey." in exchange["body"] and "AppKeyNotFound" in result["stdout"]
    finally:
        server.shutdown()
        server.server_close()


def test_commerce_error_carries_unmodified_provider_reply(monkeypatch):
    from backend import commerce

    reply = {"error": "PROVIDER_FAILED", "message": "Invalid appKey.", "upstream": {"code": "AppKeyNotFound"}}
    monkeypatch.setattr(commerce, "broker", lambda data: reply)
    with pytest.raises(Rule) as error:
        commerce.rpc("status")
    assert error.value.raw is reply


def test_official_skill_passed_to_personal_reader_is_recoverable(web, provider):
    from backend import personal_install
    from test_langgraph import prepare

    turn = prepare(web, "读取技能")
    with pytest.raises(Rule) as error:
        personal_install.read_skill_file(turn, {"id": "1688-common-html-report-generator"})
    assert error.value.status == 422 and error.value.code == "TASK_INPUT"
    assert "load_skill" in error.value.message
    assert error.value.raw["message"] == "技能未共享、已停用或已删除。"
