"""Exercise the trial build with temporary profiles. Never import a configured workspace."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
GROUPS = {
    "对话与模型": ("test_agent", "test_chat", "test_chat_model", "test_chat_protocol", "test_model_urls"),
    "录入与成交": ("test_assistant", "test_approved_matching", "test_deals", "test_slips", "test_store_link"),
    "业务与权限": ("test_business", "test_order_entries", "test_permissions", "test_identity", "test_skill_grants"),
    "MCP": ("test_granular", "test_stdio"),
}


def check_interpreter():
    try:
        if json.loads(b'{"trial":true}') != {"trial": True}:
            raise ValueError()
    except Exception:
        raise SystemExit("Python 标准库未通过 JSON 自检，请使用项目独立运行环境。") from None


def regression():
    """Use independent interpreters and profiles. Run every discovered test file exactly once."""
    found = {p.stem for p in (ROOT / "tests").glob("test_*.py")}
    covered = [f for group in GROUPS.values() for f in group]
    if len(set(covered)) != len(covered) or set(covered) - found:
        raise SystemExit("测试清单存在重复或缺失，请核对 tests 目录。")
    groups = {**GROUPS, "其他": sorted(found - set(covered))}
    for label, group in groups.items():
        if not group:
            continue
        print(f"\n{label} · {len(group)} 个文件", flush=True)
        paths = [f"tests/{name}.py" for name in group]
        with tempfile.TemporaryDirectory(prefix="junru-qa-", ignore_cleanup_errors=True) as folder:
            env = {**os.environ, "PYTHONUTF8": "1", "JUNRU_HOME": folder,
                   "JUNRU_SQLITE": "tests", "JUNRU_TRIAL": "1"}
            proc = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "--tb=short", *paths],
                                  cwd=ROOT, env=env, timeout=240)
            if proc.returncode:
                raise SystemExit(f"「{label}」未通过，退出码 {proc.returncode}。")
    print(f"\n已覆盖全部 {len(found)} 个测试文件。", flush=True)


def check_service(repeats):
    """Start one isolated HTTP service. Check identity, period and session history across logins."""
    import httpx
    import uvicorn
    sys.path.insert(0, str(ROOT))
    if any(mod in sys.modules for mod in ("backend.config", "backend.db", "backend.app")):
        raise RuntimeError("请在独立 Python 进程中启动服务测试。")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener, tempfile.TemporaryDirectory(
            prefix="junru-session-", ignore_cleanup_errors=True) as folder:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        os.environ.update(JUNRU_HOME=folder, JUNRU_PORT=str(port), JUNRU_SQLITE="test", JUNRU_TRIAL="1")
        from backend import db, config, admin
        from backend.app import app, UI_ORIGIN
        from backend.models import User, uid
        if db.use_mysql() or db.engine.dialect.name != "sqlite" or config.HOME != Path(folder):
            raise RuntimeError("测试必须使用独立临时库。")
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                               access_log=False, proxy_headers=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            start = time.monotonic()
            while not server.started:
                if not thread.is_alive() or time.monotonic() - start > 45:
                    raise TimeoutError("临时服务未能启动。")
                time.sleep(.04)
            users = []
            with db.write() as (s, _):
                for actor in ("U0", "P01", "S01", "S02", "F01", "L01", "B01"):
                    user = s.get(User, actor)
                    password = uid()
                    user.pw_hash = admin.check_password(password)
                    user.must_change = False
                    users.append((actor, user.username, password))
            count = 0
            months = ("2026-12", "2027-08", "2027-09", "2027-10", "2027-12")
            with httpx.Client(base_url=UI_ORIGIN, headers={"X-Junru": "workspace"}, trust_env=False, timeout=15) as c:
                for actor, name, pw in users:
                    c.post("/api/session/login", json=dict(username=name, password=pw)).raise_for_status()
                    for i in range(repeats):
                        month = months[i % len(months)]
                        data = c.get("/api/state", params={"month": month}).raise_for_status().json()
                        if not data["workspace"]["trial"] or data["month"] != month or data["identity"]["id"] != actor:
                            raise RuntimeError("身份、工作区或月份不符。")
                        count += 1
                        if i % len(months) == 0:
                            c.get("/api/chat/history").raise_for_status()
                            count += 1
                    c.post("/api/session/logout", json={}).raise_for_status()
                    if c.get("/api/state").status_code != 401:
                        raise RuntimeError("退出后仍可以读取业务数据。")
            print(f"连续服务已通过 · {len(users)} 个账号 · {count} 次读取 · {time.monotonic()-start:.1f} 秒")
        finally:
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("临时服务未能停止。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service-only", action="store_true", help="仅验证连续服务")
    parser.add_argument("--repeats", type=int, default=45, help="每个账号读取工作区的次数，默认 45")
    args = parser.parse_args()
    if not 1 <= args.repeats <= 1000:
        parser.error("--repeats 取 1 到 1000 的整数")
    check_interpreter()
    sys.path.insert(0, str(ROOT))
    from backend.runtime import apply_local_profile
    apply_local_profile()
    if not args.service_only:
        regression()
    check_service(args.repeats)