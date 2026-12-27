import base64
import json
import zlib

from backend import cloud
from test_agent import ask, fn, provider


def test_successful_shell_result_tells_model_to_stop_environment_probing(
        web, provider, monkeypatch):
    """Guidance can reduce redundant probes without imposing a Shell counter."""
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


def test_shell_calls_are_not_rejected_by_a_shell_specific_counter(web, provider, monkeypatch):
    """The model may continue using Shell when the task still needs work."""
    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "1")
    calls=[]

    def execute(job):
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        calls.append(raw)
        return dict(exit_code=0, network=raw["network"], installed=[], versions={},
                    files=[], output="step ok\n")

    monkeypatch.setattr(cloud, "request", execute)
    for i in range(5):
        provider.reply(fn("project_shell", command=f"python build_case_{i}.py", network=False))
    provider.reply("已完成全部 Shell 步骤。")
    result=ask(web, "执行多步脚本并完成任务", access_mode="full")
    assert len(calls)==5 and not result.get("incomplete")
