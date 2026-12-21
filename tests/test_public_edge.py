"""Private management and public HTTPS do not share a session or the launch endpoint."""
import json
import pytest
from fastapi.testclient import TestClient
from backend import auth,public_edge,admin,config
from backend.app import app
from cloud.owner_init import install

@pytest.fixture
def public_web(web,monkeypatch):
    monkeypatch.setattr(public_edge,"HOST","erp.invalid:17443")
    monkeypatch.setattr(public_edge,"KEY","unit-transport")
    headers={"X-Junru":"workspace","Host":public_edge.HOST,"X-Junru-Edge":public_edge.KEY,"X-Forwarded-Proto":"https","Origin":"https://"+public_edge.HOST}
    c=TestClient(app,base_url="https://"+public_edge.HOST,headers=headers,raise_server_exceptions=True)
    yield c
    c.close()
    (config.HOME/"first-public-login.json").unlink(missing_ok=True)

def test_https_only_signed_origin_and_browser_login(web,public_web):
    c=public_web
    summary=c.get("/api/health?challenge="+"a"*32).json()
    assert summary["public"] and "proof" not in summary and "storage" not in summary
    assert c.post("/api/session/launch",json=dict(ticket=auth.issue_ticket())).status_code==404
    assert c.post("/api/local/stop",json={}).status_code==404
    assert c.get("/auth/callback").status_code==404
    assert c.get("/api/state").status_code==401
    for names in ({"X-Forwarded-Proto":"http"},{"X-Junru-Edge":"wrong"},{"Host":"example.invalid"},{"Origin":"https://wrong.invalid"},{"Origin":""}):
        assert c.post("/api/session/login",json={},headers=names).status_code==403
    assert c.post("/api/session/login",headers={"Sec-Fetch-Site":"cross-site"},json={}).status_code==403
    assert c.post("/api/v1/agent/catalog",json={}).status_code==403
    assert c.get("/api/state",headers={"Cookie":auth.EDGE_COOKIE+"="+web.c.cookies[auth.COOKIE]}).status_code==401

def test_public_first_use_and_no_plaintext_session(web,public_web):
    from backend.models import uid
    temp=uid()
    fresh=uid()
    assert install(admin.check_password(temp))
    with pytest.raises(RuntimeError):install(admin.check_password(uid()))
    web.launch()
    assert web.state()["identity"]["role"]=="owner"
    c=public_web
    login=c.post("/api/session/login",json=dict(username="admin",password=temp))
    assert login.status_code==200 and login.json()["must_change"]
    cookie=login.headers["set-cookie"]
    assert cookie.startswith(auth.EDGE_COOKIE+"=") and all(k.lower() in cookie.lower() for k in ("Secure","HTTPOnly","SameSite=strict","Path=/"))
    assert "domain=" not in cookie.lower()
    assert c.get("/api/state").status_code==428
    bad=c.post("/api/session/password",json=dict(current="invalid",password=fresh))
    assert bad.status_code==422
    assert c.post("/api/session/password",json=dict(current=temp,password=fresh)).status_code==200
    data=c.get("/api/state").json()
    assert data["public"] and "unit-transport" not in str(data)
    assert web.c.get("/api/state").status_code==401
    assert web.c.get("/api/state",headers={"Cookie":auth.COOKIE+"="+c.cookies[auth.EDGE_COOKIE]}).status_code==401
    assert c.post("/api/session/logout",json={}).status_code==200
    assert c.get("/api/state").status_code==401
    assert c.post("/api/session/login",json=dict(username="admin",password=temp)).status_code==401
    assert c.post("/api/session/login",json=dict(username="admin",password=fresh)).json()["must_change"] is False

def test_reject_edge_outside_cloud_and_invalid_address(monkeypatch):
    profile=config.HOME/"public-edge.json"
    try:
        profile.write_text(json.dumps(dict(origin="https://erp.invalid:17443",key="1"*64)),encoding="utf8")
        monkeypatch.delenv("JUNRU_CLOUD_SITE",raising=False)
        assert public_edge.read()==("","")
        monkeypatch.setenv("JUNRU_CLOUD_SITE","1")
        assert public_edge.read()==("erp.invalid:17443","1"*64)
        profile.write_text(json.dumps(dict(origin="http://erp.invalid:80",key="1"*64)),encoding="utf8")
        with pytest.raises(RuntimeError):public_edge.read()
    finally:profile.unlink(missing_ok=True)

def test_public_store_authorization_private_account_login(public_web,monkeypatch,tmp_path):
    from backend import commerce as commerce
    from backend.models import uid
    from commerce_fixture import Sample
    broker=Sample()
    monkeypatch.setattr(commerce,"installed",lambda:True)
    monkeypatch.setattr(commerce,"rpc",broker.dispatch)
    monkeypatch.setattr(commerce,"INDEX",tmp_path/"commerce")
    c=public_web
    temp=uid()
    assert install(admin.check_password(temp))
    c.post("/api/session/login",json=dict(username="admin",password=temp)).raise_for_status()
    assert c.post("/api/commerce/start",json=dict(kind="store")).status_code==428
    c.post("/api/session/password",json=dict(current=temp,password=uid())).raise_for_status()
    blocked=c.post("/api/commerce/start",json=dict(kind="login"))
    assert blocked.status_code==409 and broker.pending is None
    flow=c.post("/api/commerce/start",json=dict(kind="store")).raise_for_status().json()
    assert flow["url"]=="https://member.1688.com/auth/oauth2/authorize"
    assert c.post("/api/commerce/poll",json=dict(flow=flow["flow"])).json()["status"]=="done"
    panel=c.get("/api/commerce/state").raise_for_status().json()
    assert len(panel["shops"])==3 and len(panel["accounts"])==5
    assert all(row["binding"] and not row["binding"]["shared"] for row in panel["shops"])
    assert all("key" not in item for item in panel["accounts"])

def test_dns_gateway_profile_and_template():
    from cloud import edge
    assert edge.validate_domain("ERP.Example.org")=="erp.example.org"
    for bad in ("",None,"test","dev-._site.com","invalid:17443","a.com/","a.com;","x..y","z-.site","10.0.0.1","ok.xyz\n"):
        with pytest.raises(SystemExit):edge.validate_domain(bad)
    body=(edge.SCRIPT/"public.nginx.in").read_text(encoding="utf8")
    assert "listen 80 " not in body and "listen 443 " not in body
    assert body.count("listen __PORT__ ssl")==2
    assert "server unix:/ingress/web.sock" in body and body.count("proxy_pass http://junru_web;")==2
    assert "--network=host" not in edge.flags() and "127.0.0.1:17321" not in body
    assert 'proxy_set_header X-Junru-Edge "__EDGE__";' in body
    assert 'if ($ssl_server_name != "__HOST__")' in body
    assert "proxy_buffering off" in body and "access_log off" in body
