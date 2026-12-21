"""Desktop launch may retry an incomplete handshake, never a failed identity check."""
import asyncio
import pytest
from scripts import cloud_desktop as desktop

def test_only_retry_unavailable_transport(monkeypatch):
    seen=[]
    async def connect(client,profile):
        seen.append(profile)
        if len(seen)==1:raise ExceptionGroup("closed",[RuntimeError("云端登录未就绪")])
        return "verified"
    async def pause(_):pass
    monkeypatch.setattr(desktop,"connect",connect)
    monkeypatch.setattr(desktop.asyncio,"sleep",pause)
    assert asyncio.run(desktop.verified_entry(None,42))=="verified" and seen==[42,42]

@pytest.mark.parametrize("reason",["站点校验失败","主机身份不符","未配置云端试用转发"])
def test_no_retry_after_identity_or_target_mismatch(monkeypatch,reason):
    called=[]
    async def connect(client,profile):
        called.append(1)
        raise ExceptionGroup("failure",[RuntimeError(reason),RuntimeError("terminal_execute")])
    monkeypatch.setattr(desktop,"connect",connect)
    with pytest.raises(ExceptionGroup):asyncio.run(desktop.verified_entry(None,None))
    assert len(called)==1
