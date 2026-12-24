import json
from pathlib import Path
import pytest
from backend import skill_hub
from backend.core import Rule


def setup_skill(tmp_path,monkeypatch,side_effect=False):
    root=tmp_path/"skills_hub"; path=root/"next-1688"/"demo"; path.mkdir(parents=True)
    (root/"manifest.json").write_text(json.dumps({"skills":[{"id":"demo","repo":"demo","side_effect":side_effect}]}),encoding="utf8")
    (path/"SKILL.md").write_text("---\nname: demo\ndescription: demo\n---\n# Demo",encoding="utf8")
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
