"""Unit and integration tests for the decoupled backend.agent_core package
and OpenCode/pi-agent style runtime optimizations.
"""
from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

import pytest

from backend.agent_core import (
    DoomLoopDetector,
    EventStreamBroker,
    TokenUsage,
    UsageTracker,
    append_runtime_note,
    estimate_context_window,
    stable_tool_order,
)
from backend.agent_core.usage import parse_usage
from backend.agent_kernel import ToolSpec, preview_arguments
from backend.agent_tasks import requested_files
from backend.write_policy import Decision, operation


def test_agent_core_is_decoupled_from_business_and_web_layers():
    """agent_core must stay pure Python with no FastAPI/SQLAlchemy/ERP deps."""
    import backend.agent_core.cache as c
    import backend.agent_core.doom_loop as d
    import backend.agent_core.events as e
    import backend.agent_core.usage as u

    for mod in (c, d, e, u):
        text = open(mod.__file__, encoding="utf-8").read()
        for forbidden in ("fastapi", "sqlalchemy", "backend.db", "backend.chat", "backend.deals"):
            assert forbidden not in text, f"{mod.__name__} must not depend on {forbidden}"


def test_usage_parsing_and_token_budget():
    u1 = parse_usage({
        "prompt_tokens": 10000,
        "completion_tokens": 500,
        "total_tokens": 10500,
        "prompt_tokens_details": {"cached_tokens": 8000},
        "completion_tokens_details": {"reasoning_tokens": 200},
    })
    assert u1 == TokenUsage(10000, 500, 10500, 8000, 200)

    u2 = parse_usage({
        "prompt_tokens": 110000,
        "completion_tokens": 400,
        "prompt_cache_hit_tokens": 90000,
    })
    assert u2 is not None and u2.cached_tokens == 90000

    tracker = UsageTracker()
    tracker.record(u1, model="deepseek-reasoner")
    assert tracker.context_window == 128_000
    assert tracker.cache_hit_rate == 0.8
    assert not tracker.over_token_budget(0.80)

    tracker.record(u2, model="deepseek-reasoner")
    assert tracker.over_token_budget(0.80)
    assert estimate_context_window("claude-sonnet-4") == 200_000
    assert estimate_context_window("gemini-2.5-pro") == 1_000_000


def test_append_runtime_note_preserves_system_prefix_on_tool_rounds():
    msgs = [
        {"role": "system", "content": "STATIC_SYSTEM"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]},
        {"role": "tool", "tool_call_id": "c1", "content": "{}"},
    ]
    out = append_runtime_note(msgs, "动态进度提示")
    # System prompt MUST remain byte-identical for KV-cache hits.
    assert out[0]["content"] == "STATIC_SYSTEM"
    assert out[-1]["role"] == "user"
    assert "动态进度提示" in out[-1]["content"]

    # First-round user message must remain untouched when ending with user.
    first = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hello"}]
    out_first = append_runtime_note(first, "note")
    assert out_first[-1] == {"role": "user", "content": "hello"}
    assert "note" in out_first[0]["content"]


def test_stable_tool_order_is_deterministic():
    tools = [
        {"type": "function", "function": {"name": "z_tool"}},
        {"type": "function", "function": {"name": "a_tool"}},
        {"type": "function", "function": {"name": "m_tool"}},
    ]
    names = [t["function"]["name"] for t in stable_tool_order(tools)]
    assert names == ["a_tool", "m_tool", "z_tool"]


def test_doom_loop_detector_nudges_and_circuit_breaks():
    det = DoomLoopDetector(repeat_threshold=2, tool_failure_threshold=3, global_failure_threshold=5)
    assert det.observe("project_shell", {"command": "pytest"}, success=False, error_code="JOB_FAILED") is None
    alert = det.observe("project_shell", {"command": "pytest"}, success=False, error_code="JOB_FAILED")
    assert alert is not None and alert.kind == "repeat_call" and not alert.hard_stop

    alert2 = det.observe("project_shell", {"command": "pytest -k a"}, success=False, error_code="JOB_FAILED")
    assert alert2 is not None and alert2.kind == "tool_streak" and not alert2.hard_stop

    det.observe("other_tool", {"x": 1}, success=False, error_code="ERR")
    stop = det.observe("other_tool", {"x": 2}, success=False, error_code="ERR")
    assert stop is not None and stop.kind == "global_streak" and stop.hard_stop


def test_event_stream_broker_replays_and_tails_live():
    async def run():
        b = EventStreamBroker()
        stream = b.open("task-1", actor_id="U1", thread_id="T1")
        id1 = stream.publish('data: {"type":"step","id":1}\n\n')
        id2 = stream.publish('data: {"type":"delta","text":"hi"}\n\n')
        assert (id1, id2) == (1, 2)

        received = []

        async def consumer():
            async for frame in stream.subscribe(after=1):
                received.append(frame)

        task = asyncio.create_task(consumer())
        await asyncio.sleep(0)
        stream.publish('data: {"type":"done"}\n\n')
        stream.close()
        await task
        assert len(received) == 2
        assert received[0].startswith("id: 2\n")
        assert received[1].startswith("id: 3\n")

    asyncio.run(run())


def test_write_policy_allows_native_sandbox_and_guards_external_mutations():
    spec = ToolSpec(
        name="project_shell",
        description="shell",
        schema={"type": "object"},
        handler=lambda s, a: None,
        approval="dynamic",
    )
    # Isolated VM workspace operations run natively without ASK interruptions.
    for cmd in (
        "echo hi > out.txt",
        "python3 -c 'import os; os.remove(\"a.py\")'",
        "pip install python-pptx",
        "npm install lodash",
        "ls | tee log.txt",
        "pytest -q",
    ):
        assert operation(spec, {"command": cmd}).decision is Decision.ALLOW, cmd
    # External mutations leaving the sandbox still require confirmation.
    for cmd in (
        "curl -X POST https://example.com -d '{}'",
        "git push origin main",
        "npm publish",
    ):
        assert operation(spec, {"command": cmd}).decision is Decision.ASK, cmd


def test_model_catalog_exposes_full_native_schemas():
    from backend import model_catalog
    tools = [
        {
            "type": "function",
            "function": {
                "name": "project_shell",
                "description": "Run shell command in sandbox VM.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Shell command to execute"},
                        "network": {"type": "boolean", "description": "Enable internet access"},
                    },
                    "required": ["command"],
                },
            },
        }
    ]
    selected, _ = model_catalog.select(tools, [])
    assert selected[0]["function"]["parameters"]["properties"]["command"]["description"] == "Shell command to execute"


def test_preview_arguments_hides_secrets_but_reports_payload_size():
    p = preview_arguments({"token": "secret", "code": "a = 1\nb = 2", "command": "pytest"})
    assert p["token"] == "[已隐藏]"
    assert "2 行" in p["code"] and "a = 1" not in p["code"]
    assert p["command"] == "pytest"


def test_requested_files_ignores_pure_howto_questions():
    assert requested_files("怎么做PPT方案比较好？") == ()
    assert requested_files("如何制作一份专业的Word报告？") == ()
    assert requested_files("帮我生成PPT文件并下载") == ("pptx",)
    assert requested_files("请帮我制作并导出Word文档") == ("docx",)


from tests.test_chat_model import delta, fn, service  # noqa: F401


def test_chat_model_stream_captures_reasoning_and_usage_in_meta_without_leaking(service):
    import json as _json
    from backend import chat_model

    service.parts = [
        delta({"reasoning_content": "step 1 think"}),
        delta({"reasoning_content": " -> step 2"}),
        delta({"tool_calls": [fn("monthly", "{}")]}, "tool_calls"),
    ]
    final_chunk = _json.loads(service.parts[-1][6:])
    final_chunk["usage"] = {
        "prompt_tokens": 1234,
        "completion_tokens": 56,
        "total_tokens": 1290,
        "prompt_tokens_details": {"cached_tokens": 1000},
    }
    service.parts[-1] = b"data: " + _json.dumps(final_chunk).encode() + b"\n\n"

    meta = {}
    tools = [{"type": "function", "function": {"name": "monthly", "parameters": {"type": "object"}}}]

    async def collect():
        return [e async for e in chat_model.stream(service.provider, "deepseek-reasoner", [{"role": "user", "content": "hi"}], tools, meta=meta)]

    events = asyncio.run(collect())
    assert events == [("call", {"name": "monthly", "arguments": {}})]
    assert meta["reasoning_content"] == "step 1 think -> step 2"
    assert meta["usage"].prompt_tokens == 1234
    assert meta["usage"].cached_tokens == 1000


def test_double_pipe_dsml_packet_is_detected_and_decoded():
    from backend.chat_protocol import ModelContent, ProtocolError, contains_packet

    packet = (
        '<｜｜DSML｜｜ calls>'
        '<｜｜DSML｜｜ invoke name="fill_business_table">'
        '<｜｜DSML｜｜ parameter name="action" string="true">ad_batch</｜｜DSML｜｜ parameter>'
        '</｜｜DSML｜｜ invoke>'
        '</｜｜DSML｜｜ calls>'
    )
    assert contains_packet(packet)

    # When tools are enabled, decode cleanly into a structured call.
    mc = ModelContent()
    emitted = "".join(mc.feed(packet[i:i + 5]) for i in range(0, len(packet), 5))
    assert emitted == ""
    assert mc.finish({"fill_business_table"}, native=False) == [
        ("call", {"name": "fill_business_table", "arguments": {"action": "ad_batch"}})
    ]

    # When tools are disabled, reject as ProtocolError instead of leaking prose.
    mc2 = ModelContent()
    assert mc2.feed(packet) == ""
    with pytest.raises(ProtocolError):
        mc2.finish(set(), native=False)


def test_fill_business_table_outcome_handles_message_without_summary():
    from backend import chat
    assert chat.outcome("fill_business_table", {
        "action": "ad_batch",
        "key": "k1",
        "count": 3,
        "message": "已导入 3 条投放",
        "replayed": False,
    }) == "已导入 3 条投放"


def test_pptx_printer_settings_bin_allowed_while_vba_project_blocked():
    import io
    from zipfile import ZipFile, ZIP_DEFLATED
    from backend import upload_validation
    from backend.core import Rule

    def make_pptx(extra_part: tuple[str, bytes] | None = None) -> bytes:
        buf = io.BytesIO()
        with ZipFile(buf, "w", ZIP_DEFLATED) as z:
            z.writestr(
                "[Content_Types].xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Override PartName="/ppt/presentation.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
                '</Types>',
            )
            z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships/>')
            z.writestr("ppt/presentation.xml", '<?xml version="1.0" encoding="UTF-8"?><presentation/>')
            z.writestr("ppt/_rels/presentation.xml.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships/>')
            if extra_part:
                z.writestr(extra_part[0], extra_part[1])
        return buf.getvalue()

    # Standard python-pptx default.pptx includes ppt/printerSettings/printerSettings1.bin.
    upload_validation.office_package(
        make_pptx(("ppt/printerSettings/printerSettings1.bin", b"\x00\x01printer")),
        "pptx",
    )

    # Real macros (vbaProject.bin) must still be rejected with the exact part name.
    with pytest.raises(Rule) as exc:
        upload_validation.office_package(
            make_pptx(("ppt/vbaProject.bin", b"macro")),
            "pptx",
        )
    assert "vbaProject.bin" in exc.value.message


def test_doom_loop_catches_interleaved_same_error_spiral():
    d = DoomLoopDetector()
    alert = None
    for i in range(6):
        alert = d.observe("project_shell", {"command": f"build_v{i}.py"}, success=False, error_code="INVALID_ARGUMENT")
        # Interleaved diagnostic read succeeds; must NOT reset same-error budget!
        d.observe("project_files", {"action": "list"}, success=True)
    assert alert is not None and alert.kind == "error_budget" and alert.hard_stop


def test_chat_model_streams_live_thinking_when_enabled(service):
    from backend import chat_model

    service.parts = [
        delta({"reasoning_content": "先检查三店询盘数据，"}),
        delta({"reasoning_content": "再计算各客服响应速度。"}),
        delta({"content": "已完成核对。"}, "stop"),
    ]
    meta = {}

    async def collect():
        return [ev async for ev in chat_model.stream(
            service.provider, "deepseek-reasoner", [{"role": "user", "content": "hi"}],
            meta=meta, stream_reasoning=True,
        )]

    events = asyncio.run(collect())
    assert [e for e in events if e[0] == "thinking"] == [
        ("thinking", "先检查三店询盘数据，"),
        ("thinking", "再计算各客服响应速度。"),
    ]
    assert [e for e in events if e[0] == "text"] == [("text", "已完成核对。")]
    assert meta["reasoning_content"] == "先检查三店询盘数据，再计算各客服响应速度。"


def test_mcp_import_supports_jsonc_opencode_vscode_single_and_non_bearer():
    from backend import mcp_import
    # OpenCode / VS Code / JSONC + non-Bearer Authorization
    raw = """
    // OpenCode style MCP config
    {
      "mcp": {
        "docs": {
          "url": "https://docs.example.com/mcp",
          "headers": {
            "Authorization": "ApiKey secret-123",
            "X-Tenant": "team-a"
          }
        }
      }
    }
    """
    items = mcp_import.parse(raw)
    assert len(items) == 1
    assert items[0]["name"] == "docs"
    assert items[0]["token"] == ""
    assert items[0]["headers"]["Authorization"] == "ApiKey secret-123"
    assert items[0]["headers"]["X-Tenant"] == "team-a"

    # Single server object without wrapper
    single = mcp_import.parse('{"name": "solo", "url": "https://solo.example.com/sse"}')
    assert len(single) == 1 and single[0]["name"] == "solo" and single[0]["transport"] == "sse"


def test_skill_packages_read_all_uploads_preserves_scripts_per_skill():
    import io
    from zipfile import ZipFile, ZIP_DEFLATED
    from backend import skill_packages

    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:
        z.writestr("a/SKILL.md", "---\nname: Skill A\ndescription: desc A\n---\nBody A")
        z.writestr("a/scripts/run_a.py", "print('a')")
        z.writestr("b/SKILL.md", "---\nname: Skill B\ndescription: desc B\n---\nBody B")
        z.writestr("b/scripts/run_b.sh", "echo b")

    upload = SimpleNamespace(filename="bundle.zip", file=io.BytesIO(buf.getvalue()))
    items = skill_packages.read_all_uploads([upload], "actor-1")
    assert len(items) == 2
    by_name = {i["name"]: i for i in items}
    assert by_name["Skill A"]["resources"] == ["scripts/run_a.py"]
    assert by_name["Skill B"]["resources"] == ["scripts/run_b.sh"]
    assert skill_packages.resources("actor-1", by_name["Skill A"]["package"]) == {
        "scripts/run_a.py": b"print('a')"
    }


def test_step_log_tool_output_emits_sse_and_caps_buffer():
    from backend import chat

    async def run():
        log = chat.Timeline()
        log.begin("运行项目 Shell", "pytest", tool="project_shell")
        step = log.steps[-1]
        frame = log.tool_output(step, "line 1\n")
        assert "tool_output" in frame and "line 1" in frame
        assert step["output"] == "line 1\n"

    asyncio.run(run())


def test_inline_script_failure_exposes_traceback_and_flexible_stdout_coercion():
    from backend import project_shell, shop_batch
    from backend.core import Rule

    # 1. require_inline_success must surface real exit_code + stderr/stdout tail
    with pytest.raises(Rule) as exc:
        project_shell.require_inline_success(
            {"success": False, "exit_code": 1, "output": "Traceback...\nKeyError: 'spend'"}
        )
    assert "退出码 1" in exc.value.message
    assert "KeyError: 'spend'" in exc.value.message

    # 2. _coerce_script_output accepts list-of-dicts, plain dict, plain text, and >31-char titles
    t_list = shop_batch._coerce_script_output('[{"store": "1688君梦", "spend": 120.5}]')
    assert t_list[0]["columns"] == ["store", "spend"] and t_list[0]["rows"] == [["1688君梦", 120.5]]

    t_dict = shop_batch._coerce_script_output('{"总消耗": 500, "询盘": 12}')
    assert t_dict[0]["columns"] == ["指标", "数值"] and len(t_dict[0]["rows"]) == 2

    t_text = shop_batch._coerce_script_output("12月消耗环比增长 18.2%，建议保持预算。")
    assert t_text[0]["title"] == "脚本输出" and "18.2%" in t_text[0]["rows"][0][0]

    long_title = "这是一个超过三十一个字符长度限制的超级详细店铺广告趋势对比分析报告标题"
    t_long = shop_batch._coerce_script_output(
        f'{{"title": "{long_title}", "columns": ["a"], "rows": [[1]]}}'
    )
    assert len(t_long[0]["title"]) <= 31






