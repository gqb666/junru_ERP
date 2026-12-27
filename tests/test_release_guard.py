"""Exercise deployment ordering without requiring Docker or touching a site."""
import pytest
from cloud import site,edge


def test_relay_is_separate_from_public_entry_and_db():
    assert len({site.WEB,site.CALC,site.OFFLINE,site.CONNECT,site.EGRESS,edge.NAME,site.DB})==7


def test_web_mounts_the_shared_dependency_volume(monkeypatch):
    commands=[]
    monkeypatch.setattr(site,"docker",lambda *args,**kwargs:commands.append(args))
    site.start_web()
    assert "junru-project-deps:/srv/environments:ro" in commands[0]
    assert "junru-shared-vm:/srv/shared-vm" in commands[0]


def test_sandbox_mounts_the_shared_agent_vm(monkeypatch, tmp_path):
    commands=[]
    monkeypatch.setattr(site,"docker",lambda *args,**kwargs:commands.append(args))
    site.start_sandbox(tmp_path)
    assert "junru-shared-vm:/shared-vm" in commands[0]


def test_collision_on_last_container_stops_nothing(monkeypatch):
    commands=[]
    def inspect(name):
        if name==site.EGRESS:raise RuntimeError("unmanaged name collision")
        return {"Id":"old"}
    monkeypatch.setattr(site,"info",inspect)
    monkeypatch.setattr(site,"docker",lambda *args:commands.append(args))
    with pytest.raises(RuntimeError,match="collision"):site.switch(None,None)
    assert not commands


def test_recover_all_previous_services_after_gateway_failure(monkeypatch):
    names=(site.WEB,site.CALC,site.OFFLINE,site.CONNECT)
    state={name:"old" for name in names}
    started=[]
    def inspect(name):
        return {"Config":{"Labels":{"junru.revision":state[name]}}} if name in state else None
    def command(op,name,*rest):
        if op=="rename":state[rest[0]]=state.pop(name)
        elif op=="start":started.append(name)
        else:assert op=="stop" and name in names
    def failed():
        state[site.EGRESS]="foreign"
        raise RuntimeError("gateway failed")
    monkeypatch.setattr(site,"info",inspect)
    monkeypatch.setattr(site,"docker",command)
    monkeypatch.setattr(site,"start_egress",failed)
    with pytest.raises(RuntimeError,match="gateway failed"):site.switch(None,None)
    assert started==list(reversed(names))
    assert state[site.EGRESS]=="foreign" and all(state[n]=="old" for n in names)


def test_tool_contracts_are_complete_and_match_runtime():
    """A partial transfer or stale contract must fail the local release check."""
    import json
    from pathlib import Path
    from agent.toolkit import TOOLS

    root = Path(__file__).resolve().parents[1]
    contracts = root / "contracts"
    catalog = json.loads((contracts / "mcp-tools.json").read_text("utf8"))
    spec = json.loads((contracts / "agent-openapi.json").read_text("utf8"))
    assert catalog["tools"] == list(TOOLS.values())
    for name, tool in TOOLS.items():
        operation = spec["paths"]["/agent/" + name]["post"]
        assert operation["operationId"] == name
        assert operation["requestBody"]["content"]["application/json"]["schema"] == tool["inputSchema"]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == tool["outputSchema"]


def test_skill_bundle_has_no_truncated_export_text():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "skills_hub" / "next-1688"
    for path in root.rglob("*"):
        if path.is_file() and path.suffix in {".md", ".py", ".js", ".mjs", ".json"}:
            text = path.read_text("utf-8-sig")
            assert "Warning: truncated output (original token count:" not in text, path.relative_to(root)
