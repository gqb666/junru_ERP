"""Actions chosen by the model over different input sources, never a live merchant."""
import json
from io import BytesIO
from subprocess import run
import sys
import pytest
from openpyxl import load_workbook
from backend import cloud,programs,db
from backend.models import Sale
from test_agent import fn,provider,ask
from test_shop_agent import shop
from test_commerce import platform
from test_store_analytics import allow3

JOIN="""names={r[0] for r in data[1]['rows']}
emit_table('双方都有',['名称','件数'],[[k,int(n)] for k,n in data[0]['rows'] if k in names])"""
EXPORT="""emit_workbook('匹配清单.xlsx',data)"""
ROLLUP="""print(sum(r[1] for r in data[0]['rows']))"""
ACCOUNTS="""by={}
for store,day,buyer,*_ in data[0]['rows']:
    by.setdefault(buyer,set()).add(store)
multi=[[k,'、'.join(sorted(v))] for k,v in by.items() if len(v)>1]
emit_workbook('跨店.xlsx',[dict(title='概况',columns=['重复率'],rows=[[len(multi)/len(by)]],formats=['%']),
                         dict(title='客户分布',columns=['旺旺账号','涉及店铺'],rows=multi)])"""


@pytest.fixture
def worker(monkeypatch):
    calls=[]
    def compute(job):
        data=job["data"]
        code=job["code"]
        calls.append(job)
        if code==programs.RUNTIME:
            assert data["source"] in (JOIN,EXPORT,ACCOUNTS)
        else:assert code==ROLLUP
        value=run([sys.executable,"-IBS","-X","utf8","-c","import sys,json\ndata=json.load(sys.stdin)\n"+code],
                  input=json.dumps(data).encode(),capture_output=True,check=True,timeout=5)
        return dict(stdout=value.stdout.decode(),engine="cloud-python")
    monkeypatch.setattr(cloud,"request",compute)
    return calls


def test_multiple_csv_inputs_preview_compute_and_followup(web,provider,worker):
    docs=[web.c.post("/api/work/upload",files={"file":(f"表{n}.csv",b,"text/csv")}).json()["file_id"]
          for n,b in enumerate((b"name,qty\nA,3\nB,5\nC,7",b"key\nC\nA"))]
    provider.reply(fn("inspect_tables",source="documents"))
    provider.reply(fn("execute_script",source="documents",code=JOIN))
    provider.reply(fn("execute_script",source="current",code=EXPORT))
    provider.reply("共有 2 种。")
    out=ask(web,"匹配两份表后导出 Excel",file_ids=docs)
    data=provider.facts()
    assert len(data[0]["data"]["tables"])==2 and data[1]["data"]["tables"][0]["count"]==2
    assert "B" not in str(worker[1]["data"]["input"][0]["rows"])
    provider.reply(fn("execute_script",source="previous",code=ROLLUP))
    provider.reply("合计十件。")
    ask(web,"上张表合计多少件",thread_id=out["thread_id"])
    assert len(worker)==3 and provider.facts()[0]["data"]["stdout"].strip()=="10"


def test_live_ledger_projection_repeats_scope_not_raw_ids(web,provider):
    with db.Session.begin() as s:
        for n in range(22):
            s.add(Sale(number=f"secret-ref-{n}",customer_id="C08",owner_id="S01",unit="隐私主体",
                team="一组",channel="线下开发",signed_on="2027-09-05",amount=15000))
    provider.reply(fn("list_orders",month="2027-09"))
    provider.reply(fn("inspect_tables",source="ledger"))
    provider.reply("已按完整范围核对。")
    ask(web,"按 9 月签约的订单做明细核对")
    first,second=provider.facts()
    assert first["data"]["total"]>10
    tabs=second["data"]["tables"]
    assert tabs[1]["count"]==first["data"]["total"] and len(tabs[1]["rows"])==3
    assert "secret-ref" not in str(tabs) and "隐私主体" not in str(tabs)
    assert "customer_id" not in str(tabs)


def test_choose_generic_script_instead_of_special_report(web,provider,platform,worker):
    allow3(web)
    from test_inquiry_overlap import compare
    provider.reply(fn("batch_shop_data",inquiries=compare(end="2026-11-03")))
    provider.reply(fn("inspect_tables",source="inputs"))
    provider.reply(fn("execute_script",source="inputs",code=ACCOUNTS))
    provider.reply("已输出完整明细。")
    out=shop(web,"2026年11月1日至3日三店跨店询盘重复率和买家详情，导出 Excel")
    assert out["type"]=="done" and out["details"]["title"]=="客户分布"
    assert len(worker)==1 and str(platform.calls).count("inquiry_data_batch_query")==9
    assert len(worker[0]["data"]["input"][0]["rows"])==39
    book=load_workbook(BytesIO(web.c.get("/api/work/files/"+out["sources"][0]["file_id"]).content))
    assert book.active.title=="客户分布" and book.active.max_row==8
    assert "100.00%" in str(out["events"])
