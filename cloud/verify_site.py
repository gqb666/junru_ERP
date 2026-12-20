"""Read-only authenticated smoke test run by the deployment, no credential output."""
import httpx
from io import BytesIO
from openpyxl import load_workbook
from backend import config
from backend.auth import issue_ticket
from backend.cloud import request
from backend.app import BUILD

def verify():
    url="http://127.0.0.1:"+str(config.WEB_PORT)
    with httpx.Client(base_url=url,timeout=25,headers={"X-Junru":"workspace"},trust_env=False) as c:
        r=c.get("/api/health").raise_for_status().json()
        assert r["version"]==BUILD and r["storage"]=="mysql-test" and r["trial"]
        assert c.get("/").raise_for_status().text.strip()==(config.ROOT/"web"/"dist"/"index.html").read_text(encoding="utf8").strip()
        c.post("/api/session/launch",json={"ticket":issue_ticket()}).raise_for_status()
        try:
            data=c.get("/api/state?month=2027-09").raise_for_status().json()
            assert data["work"]["cloud"]=="server"
            tools={t["id"] for t in data["mcp_catalog"]}
            assert {"draw_chart","write_file","run_python","shop_1688_metrics","create_workbook","ad_monitor","online_store_roi"}<=tools
            print("Authorized catalog",len(tools),"tools. Trial database verified.")
            for k in ("sales","ads","online"):
                book=load_workbook(BytesIO(c.post("/api/work/export",json={"module":k,"month":"2027-09"}).raise_for_status().content))
                assert len(book.sheetnames)>=3
            r=c.post("/api/work/tool",json={"tool":"run_python","args":{"code":"print(sum(data))","data_json":"[12,18,22]"}})
            assert r.raise_for_status().json()["stdout"]=="52\n"
            print("Excel and isolated cloud Python passed.")
            health=request({"action":"health"})
            assert health["cli"]
            print("1688 CLI installed. No live store query.")
        finally:c.post("/api/session/logout",json={}).raise_for_status()
if __name__=="__main__":verify()