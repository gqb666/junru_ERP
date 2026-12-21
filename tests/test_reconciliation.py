"""Cross-module reconciliation of selected customer, adjustment month, costs and gaps."""
from io import BytesIO

from openpyxl import load_workbook

from backend import operations
from test_identity import agent
from test_worktools import M,SHOP,issued,ad

def test_customer_filtered_details_in_reports_and_xlsx(web):
    token=issued(web,"files")
    s=web.state()
    assert len(s["details"])>2
    row=s["details"][0]
    who=next(r for r in s["customer_refs"] if r["id"]==row["customer_id"])
    result=agent(web,token,"sales_details",month=M,customer_id=who["id"])
    assert result["total"]==1
    assert result["rows"][0][0]==who["name"]
    result2=agent(web,token,"sales_details",month=M,customer=who["name"])
    assert result2==result
    info=agent(web,token,"create_workbook",month=M,dataset="details",customer_id=who["id"])
    book=load_workbook(BytesIO(web.c.get("/api/work/files/"+info["file_id"]).content))
    assert book.active.max_row==4 and book.active["A4"].value==who["name"]
    other=next(x for x in s["users"] if x["role"]=="sales" and x["id"]!=who["owner_id"])
    none=agent(web,token,"sales_details",month=M,customer_id=who["id"],seller_id=other["id"])
    assert not none["rows"] and none["total"]==0

def test_product_net_is_recognized_in_adjustment_month(web):
    token=issued(web)
    order=next(x for x in web.state()["orders"] if x["status"]=="已审核" and x["signed_on"].startswith(M) and x["amount"]>150000)
    before=agent(web,token,"product_analysis",month=M)
    web.cmd("change",id=order["id"],version=order["version"],direction="减少",effective_on="2027-10-01",reason="模拟调整",amount="1065.43")
    after=agent(web,token,"product_analysis",month=M)
    assert after==before
    product=agent(web,token,"product_analysis",month="2027-10")
    assert product["rows"] and round(sum(x[-1] for x in product["rows"]),2)==-1065.43
    assert sum(r[2] for r in product["rows"])==0
    assert round(sum(r[-1] for r in product["rows"]),2)==float(agent(web,token,"sales_summary",month="2027-10")["net_sales"])
    doc=load_workbook(BytesIO(web.c.post("/api/work/export",json={"module":"sales","month":"2027-10"}).content))
    assert round(sum(row[-1] for row in list(doc["产品销售"].values)[3:]),2)==-1065.43
    product_sheet=doc["产品销售"]
    assert product_sheet["E3"].value=="当月业绩"
    series=product_sheet._charts[0].series[0]
    assert series.tx.strRef.f=="'产品销售'!E3"
    assert series.val.numRef.f.startswith("'产品销售'!$E$4")
    for name in ("sales_details","manager_summary","channel_analysis","business_trend"):
        result=agent(web,token,name,month="2027-10")
        rows=[dict(zip(result["columns"],r)) for r in result["rows"]]
        period_rows=[r for r in rows if r.get("月份","2027-10")=="2027-10"]
        assert sum(r["签约净额"] for r in period_rows)==0
        assert round(sum(r["当月调整"] for r in period_rows),2)==-1065.43
        assert round(sum(r["当月业绩"] for r in period_rows),2)==-1065.43
    assert doc["艾总汇总表"]["C3"].value=="当月业绩"
    assert doc["艾总汇总表"]._charts[0].series[0].tx.strRef.f=="'艾总汇总表'!C3"

def report(records,stores,orders=None,grants=None):
    leads=[dict(store=shop,owner_id="Seller1",date=M+"-03",status="有效",phone_mask="") for shop in stores]
    view=dict(users=[],inquiries=leads,contract_orders=orders or [])
    return operations.online(view,records,M,grants if grants is not None else {"view_ads","view_inquiries","view_contracts"})

def costs(shop,spend,discount=0):
    return [dict(store=shop,kind="plan",month=M,platform_fee=2000,ad_discount=discount,budget=20000,wangwang_leads=3,phone_leads=0),
            dict(store=shop,kind="ad",month=M,spend=spend)]

def test_partial_spend_never_invents_combined_roi():
    shop2="1688君梦"
    data=report(costs(SHOP,10000),[SHOP,shop2])
    total=data["totals"]
    assert total["effective"]==2 and total["spend"]==10000
    assert all(total[k] is None for k in ("effective_cost","roi","net_cost","budget_gap","ad_cost","full_cost","platform_count"))
    complete=next(x for x in data["stores"] if x["label"]==SHOP)
    assert complete["net_cost"]==12000 and complete["effective_cost"]==10000
    assert {g["store"] for g in data["gaps"]}=={shop2}
    assert {g["code"] for g in data["gaps"]}=={"no_spend","no_plan"}
    # Explicit zero is an actual value, different from unrecorded.
    fixed=report(costs(SHOP,10000)+costs(shop2,0),[SHOP,shop2])
    assert fixed["totals"]["effective_cost"]==5000 and fixed["totals"]["net_cost"]==14000 and not fixed["gaps"]

def test_ad_discounts_are_never_offset_against_a_different_store():
    rows=costs(SHOP,1000,1200)+costs("1688君梦",100000)
    data=report(rows,[])
    assert data["totals"]["net_cost"] is None
    assert [(x["store"],x["code"]) for x in data["gaps"]]==[(SHOP,"discount")]
    assert not report(rows,[],grants={"view_contracts","view_inquiries"})["gaps"]

def test_gaps_for_missing_rate_count_orders_not_changes():
    order=dict(id="c1",signed_on=M+"-02",owner_id="S",channel="1688",category="首购",amount=10000,
               deal=dict(extra=dict(store=SHOP)),changes=[dict(effective_on=M+"-08",amount=-1100)])
    r=report(costs(SHOP,1100),[],[order])
    assert r["totals"]["missing_margin"]==1 and r["totals"]["profit"] is None
    assert [g["code"] for g in r["gaps"]]==["no_rate"]
    assert not report(costs(SHOP,1100),[],[order],grants={"view_ads"})["gaps"]

def test_authorized_store_gaps_match_export_and_mcp(web):
    test_month="2027-11"
    web.use("P01")
    ad(web,start=test_month+"-01",end=test_month+"-02")
    token=issued(web)
    projected=web.state(test_month)["online"]["gaps"]
    assert any(x["store"]==SHOP and x["code"]=="no_plan" for x in projected)
    result=agent(web,token,"online_gaps",month=test_month,store=SHOP)
    assert len(result["rows"])==1 and result["rows"][0][0]==SHOP
    book=load_workbook(BytesIO(web.c.post("/api/work/export",json=dict(module="online",month=test_month)).content))
    assert list(book["线上数据待补项"].values)[3][0]==SHOP
    web.use("F01")
    agent(web,issued(web),"online_gaps",403,month=test_month)


def test_platform_with_store_rows_does_not_suggest_booking_the_same_cost_twice():
    data=report(costs(SHOP,10000),[SHOP,"1688"])
    assert [(i["store"],i["code"]) for i in data["gaps"]]==[("1688","source")]
    assert data["totals"]["spend"]==10000 and data["totals"]["net_cost"] is None

def test_allocation_pool_current_month_end_and_later_refund(web):
    web.use("F01")
    t=issued(web)
    p=web.cmd("receipt",number="TEST-LATE-A",posted_on="2026-01-02",payer="模拟客户甲",amount="1300")["id"]
    web.cmd("receipt",number="TEST-LATE-B",posted_on="2026-02-02",payer="模拟客户乙",amount="400")
    web.cmd("receipt",number="TEST-LATE-C",posted_on="2026-02-11",payer="模拟客户甲",amount="100",note="模拟退回",original_id=p)
    web.cmd("receipt",number="TEST-LATE-D",posted_on="2026-03-11",payer="模拟客户甲",amount="1200",note="退清余额",original_id=p)
    f=web.state("2026-02")
    b=f["cash_balance"]
    assert (b["opening"],b["movement"],b["closing"],b["closing_count"])==(130000,30000,160000,2)
    assert b["current"]==sum(p["available"] for p in f["payments"])
    assert b["movement"]==f["totals"]["unassigned"]
    monthly=agent(web,t,"cash_balance",month="2026-02")
    assert monthly["rows"][0][:5]==["2026-02",1300,300,1600,2]
    pool=agent(web,t,"list_cash_pool",month="2026-02",limit=50)
    entry=next(row for row in pool["rows"] if row[1]=="TEST-LATE-A")
    assert entry[3:]==[1300,-100,1200,0]
    assert all("获客" not in col and "渠道" not in col for col in pool["columns"])
    body=web.c.post("/api/work/export",json=dict(module="cash",month="2026-02"))
    book=load_workbook(BytesIO(body.content))
    assert list(book["待分配余额核对"].values)[3][:5]==("2026-02",1300,300,1600,2)
    assert next(row for row in book["跨月待分配"].values if row[1]=="TEST-LATE-A")[3:]==(1300,-100,1200,0)
    web.use("P01")
    assert "cash_balance" not in web.state("2026-02")
    agent(web,issued(web),"cash_balance",403,month="2026-02")

def test_customer_rate_counts_people_not_orders_and_ignores_future_contracts():
    def lead(key,dt,status="有效"):
        return dict(id=key,status=status,owner_id="S",date=dt,store=SHOP,phone_mask="")
    def deal(key,dt,kind="首购",status="已审核"):
        return dict(inquiry_id=key,channel="1688",signed_on=dt,category=kind,status=status,owner_id="S",
                    amount=10000,deal=dict(extra=dict(store=SHOP,rate="20")),changes=[])
    view=dict(users=[],inquiries=[lead("a",M+"-02"),lead("again",M+"-04","重复"),lead("b",M+"-06"),lead("old","2027-08-22")],
        contract_orders=[deal("a",M+"-10"),deal("a",M+"-15","复购"),deal("old",M+"-25"),deal("b","2027-10-01"),deal("b",M+"-22",status="待审核")])
    rights={"view_contracts","view_inquiries"}
    data=operations.online(view,[],M,rights)
    t=data["totals"]
    assert (t["effective"],t["duplicates"],t["orders"],t["sales"])==(2,1,3,30000)
    assert (t["converted"],t["customer_rate"],t["order_rate"])==(1,.5,1.5)
    assert data["weeks"][0]["converted"]==1 and data["sellers"][0]["customer_rate"]==.5
    assert data["trend"][-2]["converted"]==0
    assert "converted" not in operations.online(view,[],M,{"view_inquiries"})["totals"]