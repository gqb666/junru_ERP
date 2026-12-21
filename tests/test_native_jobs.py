"""No installed third-party code or remote connection is needed for the unit suite."""
import base64
import json
from io import BytesIO
import pytest
from openpyxl import Workbook,load_workbook
from backend import cloud,db,playbooks
from backend.models import Workspace
from agent.extended_schemas import NATIVE
from test_agent import provider,ask,fn
from test_identity import agent
from test_worktools import ad,issued,SHOP,M

DATE=M+"-24"

@pytest.fixture
def worker(monkeypatch):
    calls=[]
    def exchange(job):
        assert job["action"]=="approved"
        calls.append(job)
        answer=dict(ok=True,entry=job["entry"],engine="accio-cli",network=False)
        if job["entry"]=="inquiry":
            def kind(p):
                return ("unmatched" if not p["first"] else "new" if p["first"]==job["date"] else
                    "returning" if p["first"]<job["date"] else "late")
            return dict(answer,groups={p["id"]:kind(p) for p in job["people"]})
        assert job["entry"]=="ad"
        book=Workbook()
        tab=book.active;tab["A1"]=job["title"]
        last=len(job["rows"])+3
        for i,row in enumerate(job["rows"],3):
            tab[f"B{i}"]=row["tool"];tab[f"C{i}"]=row["spend"]/100
            tab[f"D{i}"]=row["clicks"];tab[f"F{i}"]=row["leads"]
        for i in range(3,last+1):
            for k,a,b in (("E","C","D"),("G","F","D"),("H","C","F")):
                tab[f"{k}{i}"]=f'=IFERROR({a}{i}/{b}{i},"")'
        for k in "CDF":tab[f"{k}{last}"]=f"=SUM({k}3:{k}{last-1})"
        buf=BytesIO();book.save(buf)
        return dict(answer,xlsx=base64.b64encode(buf.getvalue()).decode())
    monkeypatch.setattr(cloud,"request",exchange)
    return calls

def inquire(web,account,date,shop=SHOP):
    return web.cmd("inquiry",date=date,account=account,platform=shop,team="一组",owner_id="S01",phone="")

def test_worker_access_and_spend(web,worker):
    ad(web,tool="测试投放一",spend="10.18",note="私有备注")
    web.use("P01")
    ad(web,tool="测试投放二",spend="148.20",clicks=0,leads=0,note="私有备注")
    ad(web,tool="其他投放",store="百度",spend="999.00")
    basic=issued(web,"playbooks","files")
    agent(web,basic,"accio_ad_monitor",403,month=M,store=SHOP)
    t=issued(web,"native","files")
    result=agent(web,t,"accio_ad_monitor",month=M,store=SHOP)
    assert len(worker)==1 and worker[0]["total"]==dict(spend=14820,clicks=0,leads=0)
    assert "私有备注" not in str(worker) and "测试投放一" not in str(worker)
    assert result["engine"]=="accio-cli" and "148.20" in result["summary"]
    report=web.c.get("/api/work/files/"+result["file_id"])
    assert load_workbook(BytesIO(report.content)).active["C4"].value=="=SUM(C3:C3)"
    preview=load_workbook(BytesIO(report.content),data_only=True).active
    assert preview["C4"].value==148.20 and preview["E3"].value is None and preview["H4"].value is None
    agent(web,t,"accio_ad_monitor",422,month=M,output="report.xlsx")
    agent(web,t,"accio_ad_monitor",422,month="2027-08")
    web.use("F01")
    assert web.c.get("/api/work/files/"+result["file_id"]).status_code==404
    web.post("work/tool",dict(tool="accio_ad_monitor",args=dict(month=M)),403)
    web.post("agent/token",dict(label="技能",days=1,scopes=["native"]),403)
    assert not set(NATIVE)&{t["id"] for t in web.state()["mcp_catalog"]}

def test_history_stays_scoped_and_deduplicates(web,worker):
    inquire(web,"外组首询",M+"-16")
    web.use("P01")
    inquire(web,"外组首询",DATE)
    inquire(web,"模拟老客一",M+"-15")
    inquire(web,"模拟老客一",DATE)
    inquire(web,"模拟新客二",DATE)
    inquire(web,"模拟新客二",DATE)
    inquire(web,"其他平台",DATE,"百度")
    before=web.state()["inquiries"]
    result=web.post("work/tool",dict(tool="accio_inquiry_check",args=dict(date=DATE,store=SHOP)))
    assert "有效 1 条，重复 3 条" in result["summary"] and "历史客户复询 1 人，首询不可见 1 人" in result["summary"]
    assert len(worker[0]["people"])==3 and not any(v in str(worker) for v in ("模拟","外组","-16","其他平台"))
    assert web.state()["inquiries"]==before
    doc=load_workbook(BytesIO(web.c.get("/api/work/files/"+result["file_id"]).content))
    assert len(doc.sheetnames)==2 and any(row[2]==2 for row in doc.worksheets[1].iter_rows(values_only=True))
    web.post("work/tool",dict(tool="accio_inquiry_check",args=dict(date=DATE,store="百度")),422)

def sources():
    crm=[dict(buyer_nick="模拟"+str(i),gmt_create=dt,last_inquiry_time=DATE) for i,dt in
        enumerate([DATE,M+"-02",M+"-25",M+"-28"])]
    chats=[dict(buyer_loginId="模拟"+str(i),dialogue=DATE+" 10:23:22 不应传出的对话") for i in [0,0,1,2,3,4]]
    chats.append(dict(buyer_loginId="昨天",date=M+"-23"))
    return dict(crm=dict(data=dict(items=crm)),inquiries=dict(data=dict(inquiries=chats)))

def test_file_join_date_filter_and_cloud_minimization(web,worker):
    t=issued(web,"files","native")
    def put(doc):return agent(web,t,"write_file",name="demo.json",content=json.dumps(doc,ensure_ascii=False))["file_id"]
    pair=sources()
    a,b=put(pair["crm"]),put(pair["inquiries"])
    agent(web,issued(web,"native"),"accio_inquiry_files",403,date=DATE,file_id=a,inquiry_file_id=b)
    r=agent(web,t,"accio_inquiry_files",date=DATE,file_id=a,inquiry_file_id=b)
    assert "当日建档 1 人，历史复询 1 人，延迟入库 2 人，缺少建档 1 人" in r["summary"]
    assert "模拟" not in str(worker) and "不应传出" not in str(worker) and len(worker[0]["people"])==5
    agent(web,t,"accio_inquiry_files",422,date=DATE,file_id=put({"crm":[]}))
    web.use("P01")
    web.post("work/tool",dict(tool="accio_inquiry_files",args=dict(date=DATE,file_id=a,inquiry_file_id=b)),404)

def test_native_chat_attachment_is_only_this_turn(web,worker,provider):
    item=web.post("work/tool",dict(tool="write_file",args=dict(name="双源.json",content=json.dumps(sources(),ensure_ascii=False))))
    provider.reply(fn("accio_inquiry_files",date=DATE));provider.reply("已核对。")
    r=ask(web,"请对一下双源询盘",file_id=item["file_id"])
    assert "accio_inquiry_files" in provider.tools(0) and item["file_id"] not in str(provider.requests)
    assert "不应传出" not in str(provider.requests) and "模拟0" not in str(provider.requests)
    assert r["sources"][0]["file_kind"]=="xlsx"
    provider.reply("可以。")
    ask(web,"可以吗")
    assert "accio_inquiry_files" not in provider.tools()

def test_native_guide_privileges_change_immediately(web,worker,monkeypatch):
    name="1688-ads-plan-monitor"
    monkeypatch.setattr(playbooks,"index",lambda:{name:dict(id=name,title="投放",summary="投放摘要",tools=[],guide="核对数据",mode="dependency",category="1688")})
    web.use("P01")
    def tools():return web.c.get("/api/work/playbooks/"+name).json()["tools"]
    assert "accio_ad_monitor" in tools()
    token=issued(web,"native")
    with db.Session.begin() as s:
        ws=s.get(Workspace,"main")
        ws.options={**ws.options,"assistants":{"roles":{"ops":{"files":False}}}}
    assert not set(NATIVE)&set(tools()) and "shop_1688_ad_channel" in tools()
    agent(web,token,"accio_ad_monitor",403,month=M)
    assert not worker

def test_skill_results_checked_before_saving(web,worker,monkeypatch):
    ad(web,tool="=1+1")
    # A malformed response must not be saved or treated as a successful workbook.
    web.post("work/tool",dict(tool="accio_ad_monitor",args=dict(month=M)),503)
    assert not web.c.get("/api/work/files").json()["items"]
    monkeypatch.setattr(cloud,"request",lambda job:dict(ok=True,engine="accio-cli",entry="inquiry",network=True,groups={}))
    inquire(web,"模拟",DATE)
    web.post("work/tool",dict(tool="accio_inquiry_check",args=dict(date=DATE)),503)