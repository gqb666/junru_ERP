"""Shared Python dependencies for project shell and skill scripts."""
import pytest
from backend import runtime_env
from backend.core import Rule
from test_agent import provider, ask, fn


def test_shared_libraries_cover_member_workspace_and_read_legacy_project(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_env, "ROOT", tmp_path)
    shared = tmp_path / runtime_env.environment_key("U1", "folder-a") / "active" / "libs"
    legacy = tmp_path / runtime_env.legacy_project_key("U1", "P1") / "active" / "libs"
    for path in (shared, legacy):
        path.mkdir(parents=True)
    assert runtime_env.libraries("U1", "folder-a", "P1") == (shared, legacy)
    assert runtime_env.libraries("U2", "folder-b") == (shared,)
    assert runtime_env.libraries("U2", "folder-a") == (shared,)
    assert runtime_env.for_turn(object()) == ()
    turn = type("Turn", (), {"actor": "U1", "directory_id": "folder-a", "project_id": "P1"})()
    assert runtime_env.for_turn(turn) == (shared, legacy)


def test_project_shell_uses_the_workspace_shared_environment(web, provider, monkeypatch):
    import base64
    import json
    import zlib
    from backend import agent_runtime, cloud, project_shell, runtime_env
    jobs = []

    def execute(job):
        raw = json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        jobs.append(raw)
        return dict(exit_code=0, network=raw["network"], installed=[], versions={}, files=[], output="ok")

    monkeypatch.setattr(cloud, "request", execute)
    provider.reply(fn("project_shell", command="python main.py"))
    provider.reply("完成")
    ask(web, "运行脚本")
    assert jobs and jobs[0]["environment"] == runtime_env.environment_key("U0", "")
    description = project_shell.capability(agent_runtime.tool)["function"]["description"]
    assert "项目 Shell 与技能脚本" in description
    schema=project_shell.capability(agent_runtime.tool)["function"]["parameters"]["properties"]
    assert {"tables","columns"} <= set(schema)


def test_official_skill_id_in_project_shell_is_a_recoverable_tool_error(web, provider):
    from backend import project_shell, skill_hub
    from test_langgraph import prepare
    turn = prepare(web, "运行官方技能")
    skill = skill_hub.get("1688-common-html-report-generator")
    with pytest.raises(Rule) as error:
        project_shell.resolve_skill(turn, {"skill_id": skill["id"]})
    assert error.value.status == 422 and error.value.code == "TASK_INPUT"
    assert "run_skill_script" in error.value.message


def test_current_table_schema_selects_named_table_and_columns():
    from types import SimpleNamespace
    from backend import agent_data
    turn=SimpleNamespace(task=SimpleNamespace(tables=[
        dict(title="按客服",columns=["客服","买家"],rows=[["甲","A"]],formats=["s","s"]),
        dict(title="汇总",columns=["数量"],rows=[[1]],formats=["#"])]),batch=None)
    result=agent_data.resolve(turn,dict(source="current",tables=["按客服"],columns=["客服"]),[])
    assert result == [dict(title="按客服",columns=["客服"],rows=[["甲"]],formats=["s"])]


def test_compound_pip_install_is_staged_in_shared_environment(web, provider, monkeypatch):
    import base64
    import json
    import zlib
    from backend import cloud, project_shell
    from test_langgraph import prepare

    jobs=[]
    def execute(job):
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        jobs.append(raw)
        return dict(exit_code=0,network=raw["network"],installed=raw["packages"],versions={},files=[],output="ok")

    monkeypatch.setattr(cloud,"request",execute)
    turn=prepare(web,"安装并检查文档依赖")
    project_shell.run(turn,dict(command="pip install python-docx matplotlib -q 2>&1 | tail -5; python -c \"import docx, matplotlib\"",network=True),[])
    assert jobs[0]["packages"]==["python-docx","matplotlib"]
    assert jobs[0]["command"].startswith("true| tail -5;")
