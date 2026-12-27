from pathlib import Path


def test_project_shell_declares_persistent_shared_workspace():
    source = (Path(__file__).resolve().parents[1] / "cloud" / "project_shell.py").read_text("utf8")
    assert 'SHARED_WORKSPACE=Path("/shared-vm")' in source
    run_body = source.split("def run(data):", 1)[1].split("\ndef exports", 1)[0]
    assert "cwd=SHARED_WORKSPACE" in run_body
    assert "TemporaryDirectory(dir=WORK)" not in run_body
