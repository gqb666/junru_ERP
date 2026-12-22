"""Two browsers, one disposable database. No requests to a live site."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend import auth,db
from backend.app import app, UI_ORIGIN
from backend.models import Audit, Payment, RequestLog, Sale, uid
from conftest import Browser
from test_permissions import apply


def payment(key):
    return dict(action="receipt",key=key,data=dict(
        number="DEMO-"+key,amount="42.57",posted_on="2027-09-19",payer="隔离验收"))


def other():
    return TestClient(app,base_url=UI_ORIGIN,headers={"X-Junru":"workspace"})


def test_receipt_retry_and_closed_key(web):
    key=uid()
    body=payment(key)
    r=web.c.post("/api/command",json=body,headers={"Idempotency-Key":key,"X-Junru-Actor":"U0"})
    assert r.status_code==200 and r.headers["X-Junru-Receipt"]==key
    assert int(r.headers["X-Junru-Revision"])==web.state()["revision"]
    replay=web.c.post("/api/command",json=body)
    assert replay.json()["replayed"] and replay.headers["X-Junru-Record"]==r.headers["X-Junru-Record"]
    receipt=web.post("command/resolve",{"key":key})
    assert receipt["state"]=="committed" and set(receipt)=={"state","key","revision"}
    web.post("command",body|dict(data=body["data"]|dict(amount="1")),409)
    web.use("F01")
    assert web.post("command/resolve",{"key":key})["state"]=="released"
    assert web.post("command",body,409)["code"]=="KEY_CLOSED"
    assert web.c.post("/api/command",json=payment(uid()),headers={"X-Junru-Actor":"U0"}).status_code==401
    assert web.c.post("/api/command",json=payment(uid()),headers={"Idempotency-Key":key}).status_code==409
    with db.Session() as s:
        assert len(s.scalars(select(Payment).filter_by(number="DEMO-"+key.upper())).all())==1
        assert len(s.scalars(select(RequestLog).filter_by(key=key)).all())==2


def test_concurrent_status_check_and_submit(web):
    def run(body):
        return web.c.post("/api/command",json=body)
    with ThreadPoolExecutor(4) as pool:
        for _ in range(5):
            key=uid()
            calls=[pool.submit(run,payment(key)) for i in range(3)]
            receipt=web.post("command/resolve",dict(key=key))
            replies=[c.result() for c in calls]
            done=receipt["state"]=="committed"
            assert all(r.status_code==(200 if done else 409) for r in replies)
            assert sum(not r.json().get("replayed") for r in replies)==(1 if done else 3)
            with db.Session() as s:
                assert len(s.scalars(select(Payment).filter_by(number="DEMO-"+key.upper())).all())==int(done)


def test_grants_invalidate_other_sessions_not_unaffected_staff(web):
    with other() as a,other() as b,other() as c:
        Browser(a).use("S01")
        Browser(b).use("S01")
        Browser(c).use("F01")
        apply(web,"sales",daily="edit")
        assert a.get("/api/revision").status_code==200
        apply(web,"sales",daily="read")
        assert [p.get("/api/state").status_code for p in (a,b,c)]==[401,401,200]
        Browser(a).use("S01")
        assert "order" not in a.get("/api/state").json()["rights"]
        web.cmd("assistant_policy",version=0,query_concurrency={"S01":4})
        assert a.get("/api/revision").status_code==200
        web.cmd("assistant_policy",version=1,users={"S01":{"chat":False}})
        assert a.get("/api/revision").status_code==401
        assert c.get("/api/revision").status_code==200
        Browser(b).launch()
        old=web.c.cookies.get(auth.COOKIE)
        apply(web,"owner",clients="read")
        assert b.get("/api/revision").status_code==401
        assert old!=web.c.cookies.get(auth.COOKIE)
        assert a.get("/api/revision",headers={"cookie":auth.COOKIE+"="+old}).status_code==401
        assert "customer" not in web.state()["rights"]


def test_waiting_command_reauthorizes_before_replay(web,monkeypatch):
    original=db.write
    arrived,release=Event(),Event()
    with other() as staff,ThreadPoolExecutor(1) as pool:
        worker=Browser(staff)
        worker.use("F01")
        body=payment(uid())
        worker.post("command",body)
        @contextmanager
        def delayed():
            if not arrived.is_set():
                arrived.set()
                assert release.wait(10)
            with original() as tx:yield tx
        monkeypatch.setattr(db,"write",delayed)
        waiting=pool.submit(staff.post,"/api/command",json=body)
        try:
            assert arrived.wait(10)
            apply(web,"finance",cash="hidden")
        finally:release.set()
        assert waiting.result().status_code==401
        worker.use("F01")
        worker.post("command",body,403)


def test_approval_queue_scope_and_replay(web):
    web.use("L01")
    before=web.state()
    pending=[o for o in before["review_orders"] if o["status"]=="待审核" and o["signed_on"].startswith("2027-09")]
    assert before["totals"]["pending"]==len(pending)>0
    job=pending[0]
    body=dict(action="review",key=uid(),data=dict(id=job["id"],version=job["version"],decision="approve"))
    web.post("command",body)
    with db.write() as (s,ws):
        o=s.get(Sale,job["id"])
        o.team="二组"
        o.owner_id="S02"
    assert all(row["id"]!=job["id"] for row in web.state()["review_orders"])
    for item in (body,body|dict(key=uid()),body|dict(key=uid(),data=body["data"]|{"id":uid()})):
        assert web.post("command",item,404)["code"]=="NOT_FOUND"


def test_masked_phone_audit_compares_normalized_source(web):
    for phone in ("13912345678","13900005678","139 0000 5678"):
        c=next(v for v in web.state()["customers"] if v["id"]=="C01")
        web.cmd("follow",customer_id=c["id"],version=c["version"],content="电话复核",phone=phone)
    with db.Session() as s:
        logs=s.scalars(select(Audit).filter_by(event="更新联系电话",target="C01")).all()
        assert len(logs)==2 and all("139****5678" in r.detail for r in logs)
        assert not any(phone in str([r.detail for r in logs]) for phone in ("13912345678","13900005678"))

def test_reset_and_disable_invalidate_every_browsers_session(web):
    with other() as first,other() as second:
        for patch in ({"password":uid()},{"enabled":False}):
            Browser(first).use("S01")
            Browser(second).use("S01")
            member=next(u for u in web.state()["users"] if u["id"]=="S01")
            attrs={k:member[k] for k in ("id","name","department_id","team","role","version")}
            web.cmd("user",**attrs,**patch)
            for client in (first,second):
                assert client.get("/api/revision").status_code==401
                assert client.post("/api/command",json=payment(uid())).status_code==401
        assert web.c.get("/api/revision").status_code==200
