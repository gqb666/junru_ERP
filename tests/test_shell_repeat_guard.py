import base64
import json
import zlib

from backend import cloud, tool_recovery
from test_agent import ask, fn, provider


def test_repeated_shell_probes_are_stopped_after_four_successes():
    records=[{"tool":"project_shell","args":{"command": "ls -a"},
              "result":{"success":True,"data":{"files":[]}}} for _ in range(4)]
    assert tool_recovery.shell_probe_limit(records,{"command":"ls"})
    assert not tool_recovery.shell_probe_limit(records,{"command":"make.pptx","outputs":["make.pptx"]})


def test_real_shell_work_is_not_mistaken_for_environment_probe():
    records=[{"tool":"project_shell","args":{"command": command},
              "result":{"success":True,"data":{"files":[]}}}
             for command in ("pip install openpyxl", "python build_report.py", "git clone repo")]
    assert not tool_recovery.shell_probe_limit(records,{"command":"python make_report.py"})
    assert not tool_recovery.shell_probe_limit(records,{"command":"pwd; pip install pillow"})


def test_no_progress_shell_work_is_bounded_after_twelve_calls():
    records=[{"tool":"project_shell","args":{"command": f"python build_{i}.py"},
              "result":{"success":True,"data":{"files":[]}}}
             for i in range(tool_recovery.MAX_SHELL_NO_PROGRESS)]
    assert tool_recovery.shell_probe_limit(records,{"command":"python build_next.py"})


def test_successful_shell_result_tells_model_to_stop_environment_probing(
        web, provider, monkeypatch):
    """A successful VM probe should steer the next model turn to deliver output."""
    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "1")

    def execute(job):
        raw = json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        return dict(exit_code=0, network=raw["network"], installed=[], versions={},
                    files=[], output="ready")

    monkeypatch.setattr(cloud, "request", execute)
    provider.reply(fn("project_shell", command="printf ready"))
    provider.reply("环境已核对，结果已交付。")
    ask(web, "核对共享执行环境并完成任务", access_mode="full")

    prompt = provider.requests[1]["messages"][0]["content"]
    assert "不要重复成功的 Shell" in prompt
    assert "如果已经满足要求就直接作答并交付结果" in prompt


def test_repeated_project_shell_calls_end_the_turn(web, provider, monkeypatch):
    """Stop a model that keeps probing the shared VM and still produce a reply.

    The mobile regression showed an endless stream of successful Shell rows
    followed by a task-center interruption.  The fifth proposal is rejected in
    the graph, so no extra VM command is sent and the model answers from the
    four successful receipts.
    """
    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "1")
    calls=[]

    def execute(job):
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        calls.append(raw)
        return dict(exit_code=0, network=raw["network"], installed=[], versions={},
                    files=[], output="probe ok\n")

    monkeypatch.setattr(cloud, "request", execute)
    commands=("ls -a", "pwd", "git status --short", "find . -maxdepth 1", "ls -la")
    for command in commands:
        provider.reply(fn("project_shell", command=command, network=False))
    provider.reply("已停止重复探查，使用已有回执完成答复。")

    from test_agent import post
    events=post(web, "检查共享虚拟机环境并告诉我结果", access_mode="full")
    if events[-1]["type"] != "done":
        print("DEBUG events", events[-6:])
        print("DEBUG calls", calls, "requests", len(provider.requests))
    result=events[-1]|dict(body="".join(e.get("text","") for e in events if e["type"]=="delta"))
    assert result["type"] == "done"
    assert len(calls) == tool_recovery.MAX_SHELL_PROBES
    assert "重复探查" in result["body"] or "已有回执" in result["body"]


def test_repeated_script_shell_calls_end_the_turn(web, provider, monkeypatch):
    """A PPT-like script loop must converge even when commands are not probes."""
    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "1")
    calls=[]

    def execute(job):
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        calls.append(raw)
        return dict(exit_code=0, network=raw["network"], installed=[], versions={},
                    files=[], output="script ran\n")

    monkeypatch.setattr(cloud, "request", execute)
    for i in range(tool_recovery.MAX_SHELL_NO_PROGRESS + 1):
        provider.reply(fn("project_shell", command=f"python build_case_{i}.py", network=False))
    provider.reply("已停止无产物脚本循环，保留已核对结果并说明缺口。")

    from test_agent import post
    events=post(web, "把询盘做成培训 PPT", access_mode="full")
    result=events[-1]|dict(body="".join(e.get("text","") for e in events if e["type"]=="delta"))
    assert result["type"] == "done"
    assert len(calls) == tool_recovery.MAX_SHELL_NO_PROGRESS
