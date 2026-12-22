"""Read-only authenticated smoke test run by the deployment, no credential output."""
import httpx
from io import BytesIO
from openpyxl import load_workbook
from backend import config
from backend.auth import issue_ticket
from backend.cloud import request
from backend.app import BUILD

def verify_offline():
    import base64
    rows=[dict(tool="自然样例",spend=12000,clicks=40,leads=2),dict(tool="=示例",spend=3000,clicks=0,leads=0)]
    result=request(dict(action="approved",entry="ad",rows=rows,title="模拟数据",date_label="2027-09",
                        total=dict(spend=15000,clicks=40,leads=2)))
    assert result["network"] is False and result["engine"]=="accio-cli"
    sheet=load_workbook(BytesIO(base64.b64decode(result["xlsx"]))).active
    assert sheet["B4"].data_type=="s" and sheet["C5"].value=="=SUM(C3:C4)"
    assert sheet["C3"].value==120 and sheet["G4"].value=='=IFERROR(F4/D4,"")'
    people=[dict(id="p"+str(i),first=v,inquiry=True) for i,v in enumerate(("2027-09-03","2027-07-06","2027-09-04",None))]
    result=request(dict(action="approved",entry="inquiry",date="2027-09-03",people=people))
    assert result["network"] is False and result["groups"]==dict(p0="new",p1="returning",p2="late",p3="unmatched")
    from openpyxl import Workbook
    doc=Workbook()
    doc.active.title="汇总"
    doc.active["B2"]="=明细!A1"
    doc.active["B3"]="=旧版停!B2"
    doc.active["B4"]="=缺失表!A2"
    doc.active["B5"]="=#REF!"
    doc.create_sheet("明细")["A1"]=20
    doc.create_sheet("旧版停")["A1"]="=#REF!"
    buf=BytesIO();doc.save(buf)
    review=request(dict(action="approved",entry="workbook",xlsx=base64.b64encode(buf.getvalue()).decode()))["review"]
    assert review["skipped"]==1 and review["formulas"]==4 and review["sheets"]==2
    assert {x[2] for x in review["issues"]}>={"F_MISSING","F_REF","F_OFF"}
    print("Verified offline scripts: ad formulas, inquiry groups, workbook review.")

def verify_public():
    from backend import public_edge
    if not public_edge.HOST:return
    # Enrollment is checked before cutting over the TLS proxy. Do not log secrets.
    transport=httpx.HTTPTransport(uds="/srv/ingress/web.sock")
    with httpx.Client(base_url="http://"+public_edge.HOST,transport=transport,trust_env=False,timeout=8) as c:
        assert c.get("/api/health",headers={"host":f"127.0.0.1:{config.WEB_PORT}"}).status_code==403
        c.headers.update({"X-Junru-Edge":public_edge.KEY,"X-Forwarded-Proto":"https"})
        health=c.get("/api/health").raise_for_status().json()
        assert health["public"] and health["trial"] and health["site"]=="cloud" and "proof" not in health
        assert c.get("/api/state").status_code==401
        assert c.get("/api/session/launch").status_code==404
        print("Public ingress socket verified")

def verify():
    verify_public()
    url="http://127.0.0.1:"+str(config.WEB_PORT)
    with httpx.Client(base_url=url,timeout=25,headers={"X-Junru":"workspace"},trust_env=False) as c:
        r=c.get("/api/health").raise_for_status().json()
        assert r["version"]==BUILD and r["storage"]=="mysql-test" and r["trial"]
        assert r["agent_engine"]=="langgraph" and r["agent_graphs"]==["junru_chat","junru_entry"]
        print("LangGraph chat and draft graphs loaded")
        assert c.get("/").raise_for_status().text.strip()==(config.ROOT/"web"/"dist"/"index.html").read_text(encoding="utf8").strip()
        c.post("/api/session/launch",json={"ticket":issue_ticket()}).raise_for_status()
        try:
            data=c.get("/api/state?month=2027-09").raise_for_status().json()
            assert data["work"]["cloud"]=="server"
            tools={t["id"] for t in data["mcp_catalog"]}
            assert {"draw_chart","write_file","run_python","shop_1688_ad_compare","shop_1688_ad_plans","shop_1688_ad_items","shop_1688_traffic","create_workbook","ad_monitor","online_store_roi"}<=tools
            assert {"ad_spend_by_source","online_by_source","search_accio_tools","read_accio_tool","request_accio_action"}<=tools
            assert len(data["work"]["stores"])>=3
            connection=c.get("/api/commerce/state").raise_for_status().json()
            assert connection["environment"]=="cloud" and len(connection["shops"])>=3
            if __import__("pathlib").Path("/srv/connect/provider.sock").is_socket():assert connection["available"]
            assert {"shop_1688_inquiry_compare","shop_1688_inquiry_details"}<=tools
            assert data["identity"]["role"]=="owner" and data["roles"]["owner"]=="超级管理员"
            assert "owner" in next(f for f in data["assistant_policy"]["features"] if f["id"]=="shop_chat")["allowed_roles"]
            expected=200 if "shop_chat" in data["assistant_rights"] else 403
            assert c.get("/api/chat/1688/history").status_code==expected
            assert c.get("/api/chat/1688/skills").status_code==expected
            print("Super administrator role and 1688 access verified.")
            print("Authorized catalog",len(tools),"tools. Trial database verified.")
            for k in ("sales","ads","online"):
                book=load_workbook(BytesIO(c.post("/api/work/export",json={"module":k,"month":"2027-09"}).raise_for_status().content))
                assert len(book.sheetnames)>=3
            r=c.post("/api/work/tool",json={"tool":"run_python","args":{"code":"print(sum(data))","data_json":"[12,18,22]"}})
            assert r.raise_for_status().json()["stdout"]=="52\n"
            print("Excel and isolated cloud Python passed.")
            verify_offline()
            health=request({"action":"health"})
            assert health["compute"]
            print("Accio-only analytics ready. No merchant data in release checks.")
        finally:c.post("/api/session/logout",json={}).raise_for_status()
if __name__=="__main__":verify()
