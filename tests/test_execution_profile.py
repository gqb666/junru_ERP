from backend import execution_profile
from test_agent import ask, fn, provider
import base64, json, zlib


def test_vm_only_is_the_production_default(monkeypatch):
    monkeypatch.delenv("JUNRU_VM_ONLY_EXECUTION", raising=False)
    assert execution_profile.vm_only()
    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "0")
    assert not execution_profile.vm_only()


def test_vm_only_turn_does_not_expose_native_office_tools(web, provider, monkeypatch):
    from test_langgraph import prepare

    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "1")
    turn = prepare(web, "制作一份培训 PPT")
    assert not turn.allowed & {"create_presentation", "create_document", "create_workbook", "run_skill_script"}
    from backend.agent_flow import definitions
    assert not {item["function"]["name"] for item in definitions(turn)} & {
        "create_presentation", "create_document", "create_workbook", "run_python", "run_skill_script"}


def test_execute_script_uses_shared_vm_in_production_profile(web, provider, monkeypatch):
    from backend import cloud, runtime_env

    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "1")
    jobs=[]
    def run(job):
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        jobs.append(raw)
        return dict(exit_code=0, output="42\n", network=False, installed=[], files=[], versions={})
    monkeypatch.setattr(cloud, "request", run)
    provider.reply(fn("execute_script", code="print(data['value'])", data_json='{"value":42}'))
    provider.reply("已完成。")
    result=ask(web,"执行 Python 计算", access_mode="full")
    assert result["type"]=="done"
    assert jobs and jobs[0]["environment"]==runtime_env.environment_key()
    assert jobs[0]["command"]=="python3 .junru_inline.py"
    assert provider.facts()[0]["data"]["engine"]=="shared-vm"
