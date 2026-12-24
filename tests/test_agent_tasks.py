"""Only fixed test code, synthetic data and a scripted provider. No network or merchant reads."""
import json
import subprocess
import sys
from datetime import date

import pytest

from backend import agent_tasks, chat, cloud, inquiry_overlap as overlap, shop_batch as batch
from backend.core import Rule
from test_agent import ask, provider, fn
from test_agent_space import AGENT,save
from test_commerce import platform
from test_shop_agent import shop
from test_shop_batch import body,download
from test_store_analytics import allow3, STORES


# Only test doubles supply these two programs. They are not in any model prompt.
GROUP = """import json
visits={}
for shop,day,key,*rest in data[0]['rows']:
    visits.setdefault(key,{}).setdefault(shop,[]).append(day)
rows=[[k,'、'.join(v),min(d for days in v.values() for d in days)] for k,v in visits.items() if len(v)>1]
print(json.dumps([dict(title='本月概览',columns=['跨店人数','重复率'],formats=['#','%'],rows=[[len(rows),len(rows)/len(visits)]]),
                  dict(title='多店询价清单',columns=['旺旺账号','涉及店铺','询盘日期'],rows=rows)]))"""
PARTS = """import json
print(json.dumps([dict(title="合计",columns=["数量"],rows=[[3]]),
    dict(title="待采购",columns=["物料","数量"],rows=[["A",1],["B",2]])]))"""
BIZ = "print(sum(float(x['data'].get('signed_amount',0)) for x in data))"
OTHER = """import json
print(json.dumps({'title':'颜色','columns':['名称','数量'],'rows':[['蓝',len(data[0]['rows'])]]}))"""


def local_worker(monkeypatch,*allowed):
    jobs=[]
    def run(job):
        assert job["code"] in allowed
        jobs.append(job)
        if job["code"]=="broken":raise Rule("代码执行失败",422,"JOB_FAILED")
        script="import json,sys\ndata=json.load(sys.stdin)\n"+job["code"]
        output=subprocess.run([sys.executable,"-IBS","-X","utf8","-c",script],input=json.dumps(job["data"]).encode(),
                              capture_output=True,timeout=5,check=True)
        return dict(stdout=output.stdout.decode(),engine="cloud-python")
    monkeypatch.setattr(cloud,"request",run)
    return jobs


def test_model_designs_computation_checks_account_set_repairs_then_delivers(web,provider,platform,monkeypatch):
    allow3(web)
    monkeypatch.setattr(chat,"day",lambda:"2026-12-23")
    calls=[]
    def sample(turn,store,link,stamp):
        assert len(provider.requests)==2  # Model decides on the analysis before the first read.
        calls.append((store,stamp))
        n=51 if store!=STORES[2] else 5
        keys={f"Demo_{i:03}" for i in range(n)}|{"only"+store}
        rows=tuple([k,None,None,None,None,None,None,"仅对话",None] for k in sorted(keys))
        return overlap.Sample(store,stamp,keys,set(),True,stamp!="2026-11-05",details=rows)
    monkeypatch.setattr(overlap,"read_day",sample)
    wrong=GROUP.replace("rows=rows)","rows=rows[:-1])")
    jobs=local_worker(monkeypatch,wrong,GROUP)
    from test_inquiry_overlap import compare
    provider.reply(fn("list_1688_stores"))
    provider.reply(fn(batch.NAME,inquiries=compare(),code=wrong,export="错误文件"))
    provider.reply(fn(batch.NAME,source="inputs",code=GROUP))
    provider.reply("已经全部做完。")
    provider.reply(fn(batch.NAME,source="current",export="按需整理"))
    provider.reply("已核样本中有 51 位买家跨店询盘，重复率 94.44%。")
    out=shop(web,"帮我查一下上个月，三个店询盘重复率，就是同一个客户在其他店也询盘了。和买家详情，制作一个excel")
    answer=body(out)
    assert "已经全部做完" not in answer and provider.facts(1)[0]["tool"]=="list_1688_stores"
    assert "Demo_000" in answer and "Demo_050" not in answer and "多店询价清单" in answer
    assert len(calls)==len(set(calls))==90 and len(jobs)==2 and jobs[0]["data"]==jobs[1]["data"]
    assert "询盘底表" not in str(provider.requests[0]) and batch.NAME in provider.tools(0)
    assert "买家详情与底表不一致" in str(provider.facts(2))
    assert "尚未生成" in str(provider.requests[4]["messages"][0])
    assert "Demo_" not in str(provider.requests[0]) and GROUP not in str(provider.requests[0])
    assert all(j["entry"]=="tables" for j in jobs) and len(web.c.get("/api/work/files").json()["items"])==1
    tab=download(web,out)
    assert tab.active.title=="多店询价清单" and tab.active.max_row==54
    assert tab["本月概览"]["B4"].number_format=="0.00%"
    assert tab.active.auto_filter.ref=="A3:C54" and tab.active.freeze_panes=="B4"
    assert tab.active["A54"].value=="Demo_050" and tab.active.sheet_view.tabSelected
    assert out["details"]["index"]==1 and out["details"]["count"]==51
    hist=web.c.get("/api/chat/1688/history").json()["threads"][0]["messages"][0]
    assert hist["answer"]==answer and GROUP not in str(hist)
    provider.reply(fn(batch.NAME,source="previous",export="再导一次"))
    provider.reply("已重新导出。")
    new=shop(web,"重新导出",thread_id=out["thread_id"])
    assert download(web,new).active.title==tab.active.title and len(calls)==90


@pytest.mark.parametrize("custom",[True,False])
def test_business_model_can_batch_its_own_read_projections_and_repair(web,provider,monkeypatch,custom):
    opts=dict(profile=save(web,AGENT)["id"]) if custom else {}
    jobs=local_worker(monkeypatch,"broken",BIZ)
    provider.reply(fn("list_orders",subject="云川环保科技"),fn("list_payments",subject="云川环保科技"))
    provider.reply(fn("run_python",use_results=True,code="broken"))
    provider.reply(fn("run_python",use_results=True,code=BIZ))
    provider.reply("合计 12.8 万。")
    assert "12.8" in ask(web,"用云川环保科技的订单和回款批量计算",**opts)["body"]
    assert len(jobs)==2 and jobs[0]["data"]==jobs[1]["data"]
    assert [x["tool"] for x in jobs[-1]["data"]]==["list_orders","list_payments"]
    assert "云川" not in str(jobs) and "JR-2709" not in str(jobs)
    assert "128000.0" in str(provider.facts()[-1])
    assert "use_results" in str(provider.requests[0]["tools"])


def test_shop_general_data_and_no_fake_queries(web,provider,platform,monkeypatch):
    allow3(web)
    jobs=local_worker(monkeypatch,PARTS)
    provider.reply(fn(batch.NAME,source="provided",code=PARTS,primary_table="待采购",export="采购清单"))
    provider.reply("共三件。")
    out=shop(web,"物料A一件，B两件，整理清单导出Excel")
    assert "待采购" in body(out) and download(web,out).active.title=="待采购"
    assert len(jobs)==1 and jobs[0]["data"]==[] and not platform.calls


def test_shop_script_over_other_returned_information(web,provider,platform,monkeypatch):
    allow3(web)
    jobs=local_worker(monkeypatch,OTHER)
    provider.reply(fn("list_1688_stores"))
    provider.reply(fn(batch.NAME,source="results",code=OTHER))
    provider.reply("已处理。")
    res=shop(web,"把店铺列表按颜色做标记")
    assert res["type"]=="done" and len(jobs)==1
    assert jobs[0]["data"][0]["rows"][0][0]=="list_1688_stores"
    assert res["details"]["title"]=="颜色"


def test_no_sources_cannot_become_successful_computation():
    with pytest.raises(Rule):agent_tasks.with_results(dict(use_results=True),[])
    with pytest.raises(Rule):agent_tasks.with_results(dict(use_results=True,data_json="[]"),[])
    a,b=STORES[:2]
    report=overlap.Report(overlap.Request((a,b),date(2026,11,1),date(2026,11,1),True,buyers="shared"),
        [overlap.Sample(a,"2026-11-01",{"demo"},set(),True,True),overlap.Sample(b,"2026-11-01",set(),{"demo"},True,True)])
    with pytest.raises(Rule,match="重复率"):
        report.check([dict(columns=["重复率"],rows=[[0]])])
    with pytest.raises(Rule,match="买家详情"):
        report.check([dict(columns=["重复率"],rows=[[1]])])


def test_only_error_type_and_line_reach_repair(monkeypatch):
    from cloud.runner import script_error
    failed=script_error(b"private test output\nERROR KeyError line 18\n")
    assert failed==dict(ok=False,error="EXEC_FAILED",exception="KeyError",line=18)
    assert script_error(b"ERROR private_value line 12\n")==dict(ok=False,error="EXEC_FAILED")
    monkeypatch.setattr(cloud,"mode",lambda:"server")
    monkeypatch.setattr(cloud,"server",lambda payload,action:failed)
    with pytest.raises(Rule,match="18 行出现 KeyError"):
        cloud.request(dict(action="python",code="pass"))


def test_primary_sheet_is_a_model_choice_and_summary_alone_cannot_meet_explicit_plan(web, provider):
    provider.reply(fn("task_plan", items=[dict(title="异常设备", proof="file", file="xlsx",
                                               sheets=["异常设备"], columns=["编号"], min_rows=1)]))
    provider.reply(fn("create_workbook", title="核查", worksheets=[
        dict(name="总体汇总", cells=[["合计"],[4]])]))
    provider.reply("已完成。")
    provider.reply(fn("create_workbook", title="核查补充", worksheets=[
        dict(name="异常设备", cells=[["编号"],["X"]])]))
    provider.reply("合计和异常设备已分开交付。")
    result=ask(web,"报表和异常清单")
    assert "已完成。" not in result["body"]
    assert result["plan"][0]["done"] and result["delivery"] == {"status":"delivered","files":2}
    sheets=[dict(title="总体汇总", rows=[[4]]), dict(title="异常设备", rows=[["X"]])]
    assert batch.primary(sheets, {}, 0) == 0
    assert batch.primary(sheets, {"primary_table":"异常设备"}, 0) == 1
    assert batch.primary(sheets, {"primary_table":"总体汇总"}, 1) == 0
    with pytest.raises(Rule):
        agent_tasks.results([dict(tool=batch.DETAIL,result=dict(success=True,data=dict(action="inquiry_messages")))])


def test_invalid_user_code_reports_line_without_secret_in_public_result():
    import ast
    from pathlib import Path
    from cloud.runner import script_error
    tree=ast.parse(Path("cloud/sandbox.py").read_text(encoding="utf8"))
    entry=next(ast.literal_eval(node.value) for node in tree.body if isinstance(node,ast.Assign) and node.targets[0].id=="ENTRY")
    raw=json.dumps(dict(code="d={}\nprint(d['private_url'])")).encode()
    proc=subprocess.run([sys.executable,"-IBS","-c",entry],input=raw,capture_output=True,timeout=5)
    assert proc.returncode==1 and script_error(proc.stdout)==dict(ok=False,error="EXEC_FAILED",exception="KeyError",line=2)
    assert b"private_url" not in proc.stdout


def test_custom_shop_agent_free_form_script_without_canned_report(web,platform,provider,monkeypatch):
    allow3(web)
    profile=save(web,AGENT|dict(channel="agent1688",name="采购助手"))["id"]
    jobs=local_worker(monkeypatch,PARTS)
    provider.reply(fn(batch.NAME,source="provided",code=PARTS,primary_table="待采购",export="采购表"))
    provider.reply("共三件。")
    out=shop(web,"物料A一件，B两件，整理清单导出Excel",profile=profile)
    assert "待采购" in body(out) and download(web,out).active.title=="待采购"
    assert jobs[0]["data"]==[] and len(jobs)==1 and not platform.calls


def test_inline_preview_keeps_identity_but_omits_long_lists():
    dates="、".join(f"2026-11-{i:02}" for i in range(1,31))
    tab=dict(title="分析",columns=["询盘日期","店铺","旺旺账号","次数"],formats=["s","s","s","#"],
             rows=[[dates,"模拟店",f"Demo_{i}",30] for i in range(12)])
    text=agent_tasks.compact_preview(tab)
    assert "Demo_0" in text and "Demo_6" not in text and "模拟店" in text
    assert "2026-11" not in text and "共 12 行" in text and tab["rows"][0][0]==dates
