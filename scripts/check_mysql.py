"""Use the installed restricted account on the trial DB only. No DDL, no commits."""
import sys,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import db,reports,assistant,trading,admin,finance,deals,slips,shops
from backend.models import *
from backend.config import hash_body
from sqlalchemy import select,func

def check():
    if not db.use_mysql():raise SystemExit("This test requires the isolated MySQL profile")
    marker="CHECK-"+uid()[:16]
    with db.Session()as s:
        tx=s.begin()
        try:
            w=s.scalar(select(Workspace).where(Workspace.id=="main").with_for_update())
            if not w.options.get('trial'):raise RuntimeError("Only simulated data allowed.")
            owner=s.get(User,'U0')
            count=s.scalar(select(func.count(Sale.id)))
            u=s.get(User,'S01')
            month="2027-09"
            t=reports.get_view(s,owner,month)['totals']
            ops=s.get(User,'P01')
            demo=dict(placed_on='2026-12-18',lead_on='2025-12-18',name='试用客户'+marker,
                      amount='1250',rate='20',product='水箱',channel='1688',category='首购',number='未录')
            history=dict(date='2025-12-18',account=demo['name'],platform='1688君如',team=u.team,owner_id=u.id,phone='')
            orig=trading.add_inquiry(s,ops,history,'manual')
            s.flush()
            shops.populate(s,ops,demo)
            assert demo['store']=='1688君如' and demo['store_inquiry_id']==orig['id']
            other=trading.add_inquiry(s,ops,history|dict(platform='1688君梦',date='2026-01-04'),'manual')
            s.flush()
            shops.populate(s,ops,demo)
            assert demo['store']=='' and len(shops.find(s,ops,demo)['matches'])==2
            demo.update(store='1688君梦',store_inquiry_id=other['id'],store_origin='chosen')
            slip=slips.create(s,ops,demo,"assistant")
            s.flush();s.expire_all()
            saved=next(r for r in slips.view(s,ops) if r['id']==slip['id'])
            assert saved['gross']==25000 and saved['status']=='待补单号'
            assert saved['row']['store_inquiry_id']==other['id']
            print("MySQL · 跨年关联、单店带出、多店选择及回读通过")
            slips.register(s,ops,dict(id=slip['id'],version=1,row=demo|dict(number=marker),confirmed=True))
            s.flush()
            assert s.scalar(select(func.count(Sale.id)))==count
            print('MySQL · 运营报单、预估毛利、后补单号及零新增合同校验通过')
            sample=dict(date='2027-09-10',account='SIM-'+marker,platform='1688',team=u.team,owner_id=u.id,phone='13800000009')
            i=trading.add_inquiry(s,owner,sample,"manual")
            s.flush()
            records=[dict(number=marker,name='试用合同',unit='模拟签约单位',owner_id=u.id,customer_id=i['customer_id'],inquiry_id=i['id'],channel='1688',
                    amount='750.25',discount='10',signed_on='2027-09-25',lines=[dict(product="方形",amount="260.00"),dict(product="管道",amount="500.25")])]
            d=assistant.put_draft(s,owner,"order","assistant","联调样例",dict(records=records,warnings=[[]]),marker,hash_body(records))
            assert s.scalar(select(func.count(Sale.id)))==count
            o=assistant.resolve_draft(s,owner,dict(id=d.id,version=1,records=records,confirmed=True))
            s.flush()
            trading.review(s,owner,dict(id=o["id"],version=1,decision="approve"))
            s.flush()
            finance.receipt(s,owner,dict(number=marker,payer='模拟付款方',posted_on='2027-09-26',amount='200.25',splits=[dict(sale_id=o["id"],amount='200.25')]))
            s.flush()
            s.expire_all()
            deals.save(s,owner,dict(id=o["id"],version=2,extra=dict(store="1688君如",won_on="2027-09-24",
                address="试用园区",client_type="模拟企业",rate="12"),check="一致",basis="模拟单据核对"))
            s.flush();s.expire_all()
            observed=reports.get_view(s,owner,month)
            actual=observed['totals']
            item=next(a for a in observed['orders'] if a['id']==o["id"])
            assert item["deal"]["estimated_gross"]==9003 and item['deal']['days']==14
            assert item["deal"]["review"]["status"]=='一致'
            assert item["signed_on"]=="2027-09-25"
            print("成交表 · 日期分开、人工核对和预估毛利润校验通过")
            delta={k:actual[k]-t[k] for k in ('sales','cash','due')}
            assert delta=={'sales':75025,'cash':20025,'due':55000},delta
            assert s.get(Draft,d.id).status=='已确认'
            print("MySQL · 询盘 → 草稿 → 人工确认 → 合同审核 → 分配回款 · 校验通过")
            from backend import matching,permissions
            policy=permissions.editor(owner)
            ops_row=policy["roles"]["ops"]|dict(contracts="edit")
            permissions.save(s,owner,dict(version=policy["version"],roles={"ops":ops_row}))
            s.flush()
            month2="2026-12"
            original=reports.get_view(s,owner,month2)["totals"]
            sample_contract=trading.new_sale(s,u,dict(number=marker+"-2",owner_id=u.id,customer_id=orig["customer_id"],
                channel="待定",signed_on=demo["placed_on"],lines=[dict(product="方形",amount="1250")],amount="1250"),"manual")
            s.flush()
            sale_id=sample_contract["id"]
            def approved_rows():
                return [r for r in reports.get_view(s,ops,month2)["contract_orders"] if r["id"]==sale_id]
            assert not approved_rows()
            trading.review(s,owner,dict(id=sale_id,version=1,decision="approve"))
            s.flush();s.expire_all()
            approved,=approved_rows()
            match=approved["deal"]["match"]
            assert match["state"]=="multiple" and not match["selected_id"] and len(match["candidates"])==2
            matching.verify(s,ops,dict(id=sale_id,version=approved["version"],match_token=match["token"],
                inquiry_id=other["id"],category="首购",channel="1688",extra=dict(address="联调园区")))
            s.flush();s.expire_all()
            confirmed,=approved_rows()
            assert confirmed["deal"]["match"]["verified"] and confirmed["deal"]["extra"]["store"]=="1688君梦"
            assert s.get(Sale,sale_id).inquiry_id==orig["id"]
            after=reports.get_view(s,owner,month2)["totals"]
            assert after["sales"]==original["sales"]+125000 and after["cash"]==original["cash"]
            assert after["approved"]==original["approved"]+1
            print("MySQL · 销售登记、审核同步、运营多选一、回读和业绩去重通过")
            policy=permissions.editor(owner)
            sales=policy["roles"]["sales"] | {"daily":"read","clients":"hidden","contracts":"hidden"}
            permissions.save(s,owner,dict(version=policy["version"],roles={"sales":sales}))
            s.flush();s.expire_all()
            scoped=reports.get_view(s,u,month)
            assert scoped["orders"] and not scoped["contract_orders"] and not scoped["customers"]
            assert "order" not in permissions.rights(u) and permissions.access(u)["daily"]=="read"
            print("MySQL · 分表权限写入、回读和只读限制校验通过")
            from backend import skills,ai_access,gateway
            from agent.toolkit import check,wrap
            added=skills.mutate(s,owner,dict(name="试用"+marker,description="内部测试",content="输出签约总额",tools=["sales_summary"]),"skill_create")
            skill_id=added["id"]
            skills.mutate(s,owner,dict(id=skill_id,version=1),"skill_publish")
            s.flush();s.expire_all()
            cfg=ai_access.editor(s,owner,skills.catalog(s))
            ai_access.save(s,owner,dict(version=cfg["version"],users={u.id:{skill_id:True,"skill_create":True,"skill_delete":False}}))
            s.flush();s.expire_all()
            view=skills.snapshot(s,u,admin.effective(s,u)[0])
            assert "skill_create" in view["assistant_rights"] and "skill_delete" not in view["assistant_rights"]
            assert any(k["id"]==skill_id and k["usable"] for k in view["skills"])
            for name in ("sales_summary","cash_summary","deal_queue"):
                result=gateway.handle(s,None,owner,name,{"month":month})
                check(name,wrap(name,"mysql-test",result,uid()),True)
            def query(name,**params):
                check(name,params)
                value=gateway.handle(s,None,owner,name,params)
                return wrap(name,"mysql-test",value,uid())["data"]
            scope=dict(month=month,external_no=marker)
            entry=query("list_orders",**scope,group_by="seller")
            receipt=query("list_payments",**scope,group_by="customer")
            assert entry["total"]==1 and entry["net_amount"]=="750.25"
            assert receipt["total"]==1 and receipt["net_received"]=="200.25"
            assert receipt["groups"][0]["net_received"]==entry["collected_to_date"]
            assert query("receivables",**scope)["receivable"]=="550.00"
            assert query("get_payment",number=marker)["allocated"]=="200.25"
            assert query("list_deals",**scope)["total"]==1
            print("MySQL · 指定合同、多表筛选、分组、分摊回款和未收一致")
            skills.mutate(s,owner,dict(id=skill_id,version=2),"skill_delete")
            s.flush();s.expire_all()
            assert s.get(Draft,skill_id).status=="回收站"
            skills.mutate(s,owner,dict(id=skill_id,version=3),"skill_restore")
            s.flush();s.expire_all()
            assert s.get(Draft,skill_id).status=="草稿"
            print("MySQL · 技能草稿、发布、个人授权、查询投影、回收站和恢复校验通过")
        finally:
            tx.rollback()
    with db.Session()as s:
        for cls in [Sale,Payment]:assert s.scalar(select(cls.id).where(cls.number==marker)) is None
        assert s.scalar(select(Draft.id).where(Draft.request_key==marker)) is None
        assert s.get(Draft,slip['id']) is None
        assert s.get(Sale,sale_id) is None
        assert s.get(Draft,skill_id) is None
        assert not s.scalar(select(Inquiry.id).where(Inquiry.account==history['account']))
        assert s.scalar(select(Inquiry.id).where(Inquiry.account=='SIM-'+marker)) is None
        print("已回滚临时样例，独立连接复查通过。")

if __name__=='__main__':check()
