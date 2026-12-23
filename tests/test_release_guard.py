"""Exercise deployment ordering without requiring Docker or touching a site."""
import pytest
from cloud import site,edge


def test_relay_is_separate_from_public_entry_and_db():
    assert len({site.WEB,site.CALC,site.OFFLINE,site.CONNECT,site.EGRESS,edge.NAME,site.DB})==7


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
