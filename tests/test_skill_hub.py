import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from backend import skill_hub
from backend import shop_agent
from backend.core import Rule


def setup_skill(tmp_path,monkeypatch,side_effect=False,skill_id="demo"):
    root=tmp_path/"skills_hub"; path=root/"next-1688"/skill_id;path.mkdir(parents=True)
    (root/"manifest.json").write_text(json.dumps({"skills":[{"id":skill_id,"repo":"demo","side_effect":side_effect}]}),encoding="utf8")
    (path/"SKILL.md").write_text(f"---\nname: {skill_id}\ndescription: demo\n---\n# Demo",encoding="utf8")
    (path/"script.py").write_text("import os\nprint('AK='+os.getenv('ALI_1688_AK',''))",encoding="utf8")
    monkeypatch.setattr(skill_hub,"ROOT",root);monkeypatch.setattr(skill_hub,"MANIFEST",root/"manifest.json")
    return path


def test_scan_and_run_skill_script_redacts_credentials(tmp_path,monkeypatch):
    setup_skill(tmp_path,monkeypatch)
    rows=skill_hub.scan()
    assert rows[0]["id"]=="demo" and rows[0]["status"]=="ready"
    monkeypatch.setattr(skill_hub,"credentials_for_turn",lambda turn,item:{"ALI_1688_AK":"secret-ak"})
    result=skill_hub.run(object(),{"skill_name":"demo","script_path":"script.py"})
    assert result["success"] and "secret-ak" not in result["stdout"] and "[REDACTED]" in result["stdout"]


def test_skill_script_rejects_unregistered_and_path_traversal(tmp_path,monkeypatch):
    setup_skill(tmp_path,monkeypatch)
    with pytest.raises(Rule):skill_hub.run(object(),{"skill_name":"unknown","script_path":"script.py"})
    with pytest.raises(Rule):skill_hub.run(object(),{"skill_name":"demo","script_path":"../script.py"})


def test_write_skill_is_marked_for_confirmation(tmp_path,monkeypatch):
    setup_skill(tmp_path,monkeypatch,True)
    assert skill_hub.side_effect("demo")


def test_encrypted_workspace_credential_makes_skill_ready(tmp_path,monkeypatch):
    setup_skill(tmp_path,monkeypatch,skill_id="1688-demo")
    workspace=SimpleNamespace(options={})
    user=SimpleNamespace(role="admin")
    monkeypatch.setattr(skill_hub.permissions,"workspace",lambda u:workspace)
    monkeypatch.setattr(skill_hub,"rights",lambda u:{"admin"})
    skill_hub.save_credentials(None,user,{"ALI_1688_AK":"encrypted-value"})
    assert "encrypted-value" not in workspace.options["skill_credentials_enc"]
    rows=skill_hub.scan(configured_keys=skill_hub.configured_keys(object(),user))
    assert rows[0]["status"]=="ready"


def test_mjs_skill_uses_node_command(tmp_path,monkeypatch):
    path=setup_skill(tmp_path,monkeypatch)
    script=path/"report.mjs";script.write_text("console.log('ok')",encoding="utf8")
    calls=[]
    monkeypatch.setattr(skill_hub,"credentials_for_turn",lambda turn,item:{})
    monkeypatch.setattr(skill_hub.subprocess,"run",lambda command,**kwargs:calls.append(command) or SimpleNamespace(returncode=0,stdout="ok",stderr=""))
    result=skill_hub.run(object(),{"skill_name":"demo","script_path":"report.mjs"})
    assert result["success"] and calls[0][:2]==["node",str(script)]


def test_generated_html_is_saved_and_attached_to_evidence(tmp_path,monkeypatch):
    path=setup_skill(tmp_path,monkeypatch)
    (path/"report.py").write_text("from pathlib import Path\nPath('report.html').write_text('<h1>ok</h1>')",encoding="utf8")
    monkeypatch.setattr(skill_hub,"credentials_for_turn",lambda turn,item:{})
    saved=[]
    monkeypatch.setattr(skill_hub.artifacts,"save",lambda user,name,data,source: saved.append((name,data,source)) or {"id":"a"*32,"name":name,"size":len(data),"kind":"html"})
    turn=SimpleNamespace(evidence=SimpleNamespace(sources=[]),verify=lambda session:SimpleNamespace(id="U1"))
    result=skill_hub.run(turn,{"skill_name":"demo","script_path":"report.py"})
    assert result["files"] and result["files"][0]["name"].endswith("report.html")
    assert saved and turn.evidence.sources[0]["file_id"]=="a"*32


def test_skill_script_imports_shared_python_packages(tmp_path,monkeypatch):
    path=setup_skill(tmp_path,monkeypatch)
    libs=tmp_path/"shared-env"/"active"/"libs";libs.mkdir(parents=True)
    (libs/"junru_shared_demo.py").write_text("VALUE='from-shared-environment'",encoding="utf8")
    (path/"uses_shared.py").write_text("import junru_shared_demo\nprint(junru_shared_demo.VALUE)",encoding="utf8")
    monkeypatch.setattr(skill_hub.runtime_env,"for_turn",lambda turn:(libs,))
    monkeypatch.setattr(skill_hub,"credentials_for_turn",lambda turn,item:{})
    result=skill_hub.run(object(),{"skill_name":"demo","script_path":"uses_shared.py"})
    assert result["success"] and "from-shared-environment" in result["stdout"]


def test_shop_agent_allowed_includes_web_and_skill_tools(monkeypatch):
    native={"web_search","web_fetch","run_skill_script"}
    monkeypatch.setattr(shop_agent.acl,"allowed_tools",lambda user:native)
    assert native <= shop_agent.allowed(object())
