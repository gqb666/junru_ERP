"""Test only a synthetic process object. Do not change the host scheduler."""
import sys
from types import SimpleNamespace
from backend import runtime


def test_profile_is_optional_and_scoped(tmp_path, monkeypatch):
    monkeypatch.delenv("JUNRU_CPU_MASK", raising=False)
    assert runtime.local_cpu_mask(tmp_path) == 0
    (tmp_path / "junru-cpu-mask.txt").write_text("0xf0\n", encoding="ascii")
    assert runtime.local_cpu_mask(tmp_path) == 240
    for value in ("0", "-1", "0x10000000000000000"):
        monkeypatch.setenv("JUNRU_CPU_MASK", value)
        assert runtime.local_cpu_mask(tmp_path) == 0


def test_profile_only_narrows_current_process(tmp_path, monkeypatch):
    applied = []
    fake = SimpleNamespace(GetProcessAffinityMask=lambda p: (0x0f, 0xff),
                           SetProcessAffinityMask=lambda p,m: applied.append((p,m)))
    monkeypatch.setitem(sys.modules, "win32process", fake)
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(GetCurrentProcess=lambda: "self"))
    monkeypatch.setitem(sys.modules, "pywintypes", SimpleNamespace(error=RuntimeError))
    monkeypatch.setattr(sys, "platform", "win32")
    for value in ("ignored", "0xf0", "0x00", "0xff", "0x99"):
        monkeypatch.setenv("JUNRU_CPU_MASK", value)
        runtime.apply_local_profile(tmp_path)
    assert applied == [("self", 9)]
    def rejected(process):
        raise RuntimeError("not available")
    fake.GetProcessAffinityMask = rejected
    assert runtime.apply_local_profile(tmp_path) == 0
    assert applied == [("self", 9)]