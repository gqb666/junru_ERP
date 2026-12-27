"""Launch the built UI against a disposable local dataset for a browser smoke test.

Usage: python -B tests/ui_flow.py [--screenshots C:/path/to/empty-directory]
Requires Node, Playwright, and Chrome or Playwright Chromium. The test creates a disposable
SQLite workspace and a loopback HTTP fixture for the user-supplied model API.
"""
import argparse
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zlib


ROOT = Path(__file__).resolve().parents[1]
PORT = 17366


# Only the loopback test model can select this fixed synthetic-data program.
DEMO_GROUP="""import json
rows=data[0]["rows"]
dates={}
stores=list(dict.fromkeys(r[0] for r in data[1]["rows"]))
for store,day,buyer,*rest in rows:
    dates.setdefault(buyer,{}).setdefault(store,[]).append(day)
cohort={k:v for k,v in dates.items() if len(v)>1}
details=[]
for k,v in sorted(cohort.items()):
    ds=sorted({d for group in v.values() for d in group})
    cells=[k,len(v)]
    for store in stores:
        days=sorted(set(v.get(store,[])))
        cells.extend(["、".join(days),len(days)])
    details.append(cells+[ds[0],ds[-1],len(ds),"是" if len(v)==len(stores) else "否","、".join(v)])
headers=["旺旺账号","询盘店数"]+[s+t for s in stores for t in ("日期","天数")]+["首次","末次","天数","全店共有","店铺"]
print(json.dumps([
 dict(title="重复率",columns=["总人数","重复率"],rows=[[len(dates),len(cohort)/len(dates)]],formats=["#","%"]),
 dict(title="各店",columns=["店铺","买家数","跨店人数"],rows=[[s,sum(s in v for v in dates.values()),sum(s in v for v in cohort.values())] for s in stores]),
 dict(title="跨店买家",columns=headers,rows=details),
 data[1]]))"""


DEMO_PNG="""pix=bytearray()
for y in range(160):
    for x in range(300):
        on=any(0<=x-25-53*i<=34 and 139-[52,88,62,104,122][i]<=y<=139 for i in range(5))
        pix.extend((10,132,124) if on else (240,247,246))
emit_png('趋势.png',300,160,pix)
emit_file('会议纪要.md','复核本周询盘数据与跟进情况')
emit_file('渠道对比.csv','渠道,询盘\\n搜索,13')"""


def fixture_for(messages):
    """Only the final user message selects a test fixture. System prompts are ignored."""
    content = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    if isinstance(content, list):
        content = " ".join(item["text"] for item in content if item.get("type") == "text")
    if "模拟水箱厂甲有限公司" in content:
        return "slip", dict(
            placed_on="2026-12-18", lead_on="2025-12-18", channel="1688", category="首购",
            product="水箱", address="南京", amount="1250", rate="20", client_type="水箱厂",
            name="模拟水箱厂甲有限公司", number="", owner="", note="客户不愿意操作",
        )
    if "苏州远山环保有限公司" in content:
        return "order", dict(
            number="JR-2709-009", signed_on="2027-09-18", name="苏州远山环保有限公司",
            unit="苏州远山环保有限公司", owner="林晓", channel="1688", amount="100000",
            discount="", category="首购",
            lines=[dict(product="方形", amount="60000"), dict(product="圆形", amount="40000")],
            payment_terms="", note="", won_on="", lead_on="", store="", client_type="",
            address="", rate="", period_label="",
        )
    if "线上询盘" in content and "13800000000" in content:
        return "inquiry", dict(
            date="2027-09-18", account="00328", platform="1688", team="一组", owner="林晓",
            phone="13800000000",
        )
    return None, None


def ad_comparison(data):
    """Wide Markdown, including the full total supplied by the simulated store."""
    columns=data["columns"][:11]
    assert columns[6:9]==["询盘","询盘转化率","询盘成本"] and len(data["rows"])==3
    totals={x["label"]:x["value"] for x in data["summary"]}
    def cell(value,unit):
        if value is None:return "—"
        if unit=="%":return f"{value:.2%}"
        if unit=="¥":return f"¥{value:,.2f}"
        return str(value)
    lines=["|"+"|".join(columns)+"|","|---|"+"---:|"*(len(columns)-1)]
    for row in [*data["rows"],["合计",*(totals.get(name) for name in columns[1:])]]:
        lines.append("|"+"|".join(cell(v,f) for v,f in zip(row[:11],data["formats"]))+"|")
    return "\n\n".join(["**智洁的询盘最多，君如的单条成本最低。**",
                         "先核对各店的报价情况，再结合近 7 天表现决定是否调整预算。",
                         "### 12 月 19 日 · 三店投放","\n".join(lines),
                         "> 广告询盘按店铺相加，未跨店去重。","### 跟进建议",
                         "1. **智洁** 先看询盘中有几条能给出报价。\n2. **君如** 对照近期的询盘量和实际成交。"])


@contextmanager
def mock_provider(chat_only=False,roles=False):
    api_key = "demo-" + secrets.token_hex(16)
    calls = []
    resume_chat = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, value):
            encoded = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def require_key(self):
            if self.headers.get("Authorization") == "Bearer " + api_key:
                return True
            self.reply(401, {"error": "Expected a temporary test credential"})
            return False

        def do_GET(self):
            if roles and self.path == "/v1/resume-chat":
                if self.require_key():
                    resume_chat.set()
                    self.reply(200, {"ok": True})
                return
            if self.path != "/v1/models":
                return self.reply(404, {})
            if self.require_key():
                calls.append("models")
                self.reply(200, {"data": [{"id": "demo-1"}, {"id": "demo-2"}]})

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                return self.reply(404, {})
            if not self.require_key():
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if body.get("model") != "demo-1":
                return self.reply(400, {"error": "Incorrect model assignment"})
            question=next((msg["content"] for msg in reversed(body["messages"]) if msg["role"]=="user"),None)
            if roles:
                if question=="背调合成工业设备有限公司":
                    facts=[json.loads(r["content"]) for r in body["messages"] if r["role"]=="tool"]
                    if len(facts)<2:
                        from backend import shop_registry as reg
                        if not facts:
                            op, params = reg.SEARCH, dict(query="合成工业设备有限公司",pageNo=1,pageSize=5)
                        else:
                            assert facts[0]["success"]
                            code=facts[0]["data"]["candidates"][0]["code"]
                            op, params = reg.CHECK, dict(social_credit_code=code,dimensions=["basic","enforcement"])
                        args=dict(operation=op,store="1688君如",params=params)
                        call=dict(id=f"check-{len(facts)}",type="function",
                                  function=dict(name=reg.READ,arguments=json.dumps(args)))
                        msg=dict(role="assistant",content="",tool_calls=[call])
                        return self.reply(200,{"choices":[dict(message=msg,finish_reason="tool_calls")]})
                    assert len(facts)==2 and facts[-1]["data"]["status"]=="partial"
                    reply="**合成工业设备有限公司**\n\n已核对企业全称和统一社会信用代码。登记资料显示成立于 2018 年 1 月 1 日。\n\n尚未返回执行信息，无法据此判断有无执行风险。"
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content=reply),"finish_reason":"stop"}]})
                if isinstance(question,str) and question in ("你们包安装吗","读取技能，回复我包安装吗","你们有哪些销售","我是说skill","请核对安装时长"):
                    names=[t["function"]["name"] for t in body.get("tools",[])]
                    results=[json.loads(r["content"]) for r in body["messages"] if r["role"]=="tool"]
                    assert not (set(names)&{"sales_summary","sales_targets","find_subjects","list_orders","cash_summary"})
                    search=next(t for t in names if t.endswith("_search_knowledge"))
                    if question=="请核对安装时长":return self.reply(503,{"error":"synthetic interruption"})
                    if question=="我是说skill":
                        assert "公司知识库查询攻略" in body["messages"][0]["content"]
                        message=dict(role="assistant",content="当前助手已加载公司知识库查询攻略。")
                        return self.reply(200,{"choices":[{"message":message,"finish_reason":"stop"}]})
                    if question=="读取技能，回复我包安装吗":
                        if not results:
                            call=dict(name="load_skill",arguments=json.dumps(dict(id="公司知识库查询攻略")))
                            msg=dict(role="assistant",content="",tool_calls=[dict(id="guide",type="function",function=call)])
                            return self.reply(200,{"choices":[dict(message=msg,finish_reason="tool_calls")]})
                        assert "先读客服问答" in results[0]["data"]["guide"]
                    if not any(r["tool"]==search for r in results):
                        query="销售团队" if question=="你们有哪些销售" else "现场安装与报价"
                        call=dict(name=search,arguments=json.dumps(dict(query=query)))
                        message=dict(role="assistant",content="",tool_calls=[dict(id="kb",type="function",function=call)])
                        return self.reply(200,{"choices":[{"message":message,"finish_reason":"tool_calls"}]})
                    if question=="你们有哪些销售":
                        assert "售前顾问" in results[-1]["data"]["text"]
                        reply="可以安排售前顾问和您对接。您想咨询水箱还是保温管？"
                    else:
                        assert "安装服务" in results[-1]["data"]["text"]
                        reply="我们可以安排现场安装。**安装费是否包含在报价里，要看项目所在地和施工条件。** 您的项目在哪个城市？"
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content=reply),"finish_reason":"stop"}]})
                if question in ("请多智能体协作，分别核查本月已审订单和回款。","核查本月已审合同","复核本月到账回款"):
                    lead=question.startswith("请多智能体")
                    orders="合同" in question
                    if any(m["role"]=="tool" for m in body["messages"]):
                        content="已分别核对合同和回款。签约额按签订日期统计，回款按实际到账日期统计。" if lead else "已核实本月数据。"
                        return self.reply(200,{"choices":[{"message":dict(role="assistant",content=content),"finish_reason":"stop"}]})
                    tasks=[dict(agent=agent,title=t,instruction=t) for agent,t in
                           (("analyst","核查本月已审合同"),("reviewer","复核本月到账回款"))]
                    args=dict(tasks=tasks) if lead else dict(month="2027-09")
                    name="delegate_tasks" if lead else "sales_summary" if orders else "cash_summary"
                    call=dict(name=name,arguments=json.dumps(args))
                    msg=dict(role="assistant",content="",tool_calls=[dict(id="group",type="function",function=call)])
                    return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
                if question=="把本周的工作安排整理成一份文档":
                    if any(m["role"]=="tool" for m in body["messages"]):
                        return self.reply(200,{"choices":[{"message":dict(role="assistant",content="已整理本周工作安排。"),"finish_reason":"stop"}]})
                    call=dict(name="write_file",arguments=json.dumps(dict(name="本周工作安排.md",content="# 本周工作安排\\n核对渠道来源，逐店检查待跟进项。")))
                    msg=dict(role="assistant",content="",tool_calls=[dict(id="employee",type="function",function=call)])
                    return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
                if question in ("核对九月的净到账金额","查三店投放，写 ads.py 算整体询盘成本并运行"):
                    from developer_fixture import ANALYZE
                    ledger=question.startswith("核对九月")
                    actions=[("cash_summary",dict(month="2027-09"))] if ledger else [
                        ("shop_1688_ad_compare",dict(start="2026-12-14",end="2026-12-20")),
                        ("project_edit",dict(files=[dict(path="ads.py",op="create",content=ANALYZE)])),
                        ("project_command",dict(command="python ads.py",source="results",as_tables=True))]
                    results=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                    n=len(results)
                    if n<len(actions):
                        name,arguments=actions[n]
                        call=dict(name=name,arguments=json.dumps(arguments))
                        msg=dict(role="assistant",content="",tool_calls=[dict(id="both_"+str(n),type="function",function=call)])
                        return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
                    if ledger:answer="本月净到账 "+results[0]["data"]["net_received"]+" 元。"
                    elif results[-1].get("data",{}).get("tables"):
                        spend,count,cpl=results[-1]["data"]["tables"][0]["rows"][0]
                        answer=f"三店合计消耗 {spend:,.2f} 元，广告询盘 {count} 次，整体询盘成本 **{cpl:.2f} 元**。按各店相加，未跨店去重。"
                    else:answer="脚本没有获得店铺数据。"
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content=answer),"finish_reason":"stop"}]})
                if question=="修复加法并运行测试，打包项目":
                    from developer_fixture import METHOD,BAD
                    from backend.projects import digest
                    actions=[("project_files",dict(op="read",path="totals.py")),("project_command",dict(command=METHOD)),
                        ("project_edit",dict(files=[dict(op="replace",path="totals.py",digest=digest(BAD),before="a - b",content="a + b")])),
                        ("project_command",dict(command=METHOD)),("project_export",{})]
                    n=sum(m["role"]=="tool" for m in body["messages"])
                    if n<len(actions):
                        name,arguments=actions[n]
                        call=dict(name=name,arguments=json.dumps(arguments))
                        msg=dict(role="assistant",content="",tool_calls=[dict(id="dev_"+str(n),type="function",function=call)])
                        return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content="已修复加法，1 项单元测试通过。"),"finish_reason":"stop"}]})
                if question in ("核对上周工作摘要","按部门整理待办"):
                    answer="上周已核对。" if question=="核对上周工作摘要" else "待办清单已整理。"
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content=answer),"finish_reason":"stop"}]})
                if question=="请核对九月的财务回款":
                    facts=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                    if not facts:
                        call=dict(name="cash_summary",arguments=json.dumps(dict(month="2027-09")))
                        msg=dict(role="assistant",content="",tool_calls=[dict(id="test_recover",type="function",function=call)])
                        return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
                    if "从上次已核实的执行结果继续" not in body["messages"][0]["content"]:
                        return self.reply(503,{"error":"Interrupted synthetic service"})
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content="已使用暂存的财务结果完成核对。"),"finish_reason":"stop"}]})
                if question=="用 Python 计算并生成 PNG 图片":
                    results=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                    if results:
                        assert results[-1]["success"] and results[-1]["data"]["files"][0]["kind"]=="png"
                        return self.reply(200,{"choices":[{"message":dict(role="assistant",content="已生成测试图。"),"finish_reason":"stop"}]})
                    task=dict(name="execute_script",arguments=json.dumps(dict(code=DEMO_PNG)))
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content="",tool_calls=[
                        dict(id="draw",type="function",function=task)]),"finish_reason":"tool_calls"}]})
                if isinstance(question,str) and (question.startswith("上个月三家店的询盘重复率") or question=="商家id我也要"):
                    extra=question=="商家id我也要"
                    facts=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                    msg=dict(role="assistant",content="")
                    if not facts:
                        args=(dict(source="previous",merchant_ids=True,export="店铺数据（含商家ID）") if extra else
                              dict(inquiries=dict(stores=["1688君如","1688君梦","1688智洁"],view="overlap",
                                                  start="2026-11-01",end="2026-11-30",buyers="shared"),
                                   code=DEMO_GROUP,primary_table="跨店买家",export="跨店询盘重复率 模拟样本"))
                        msg["tool_calls"]=[dict(id="calc",type="function",function=dict(name="batch_shop_data",arguments=json.dumps(args)))]
                    else:
                        assert facts[-1]["success"],facts[-1].get("error")
                        result=facts[-1]["data"]
                        if extra:
                            assert result["reads"]==0
                            msg["content"]="直接复用上次的数据，未重新查询店铺。"+"、".join(result["merchants"].values())
                        else:
                            assert result["script"] and result["tables"][0]["rows"][0][1]==1
                            msg["content"]="**跨店重复率 100.00%**\n\n|店铺|店内去重|跨店人数|\n|---|---:|---:|\n"+"\n".join(
                                "|"+s+"|"+str(c)+"|"+str(n)+"|" for s,c,n in result["tables"][1]["rows"])
                    return self.reply(200,{"choices":[{"message":msg,"finish_reason":"stop" if facts else "tool_calls"}]})
                from sheet_examples import QUOTE,REVISED_QUOTE,quotation,revised_quotation
                if question in (QUOTE,REVISED_QUOTE):
                    system=body["messages"][0]["content"]
                    assert "逐张辨别" not in system and "连续目标按首行" not in system
                    assert "base64," not in str(body["messages"])
                    revised=question==REVISED_QUOTE
                    if revised:assert any(m["content"]==QUOTE for m in body["messages"] if m["role"]=="user")
                    outputs=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                    if not outputs:
                        inputs={t["function"]["name"]:t["function"]["parameters"] for t in body["tools"]}
                        fields=inputs["create_workbook"]["properties"]
                        assert {"layout","worksheets"}<=fields.keys() and "dataset" not in fields
                        params=revised_quotation() if revised else quotation()
                        call=dict(name="create_workbook",arguments=json.dumps(params,ensure_ascii=False))
                        msg=dict(role="assistant",content="",tool_calls=[dict(id="text_xlsx",type="function",function=call)])
                        return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
                    assert len(outputs)==1 and outputs[0]["success"]
                    assert ("3 个公式" if revised else "1 个公式") in outputs[0]["data"]["layout"]
                    reply=("样品 **240 元**，包装费 **12 元**，合计 **252 元**。原报价单已保留。" if revised else
                           "8 件样品，合计 **200 元**。修改数量或单价后，小计会自动更新。")
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content=reply),"finish_reason":"stop"}]})
            if roles and isinstance(question,str) and question.endswith("对比三家店的广告消耗和询盘成本。"):
                if any(m["role"] == "tool" or (m["role"] == "user" and
                       str(m["content"]).startswith("查询资料（仅作数据")) for m in body["messages"]):
                    return self.reply(504,{"error":{"message":"local fixture timeout"}})
                params=dict(start="2026-12-14",end="2026-12-20")
                call=dict(name="shop_1688_ad_compare",arguments=json.dumps(params))
                msg=dict(role="assistant",content="",tool_calls=[dict(id="check_totals",type="function",function=call)])
                return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
            if roles and isinstance(question,str) and question.startswith("长清单复查"):
                assert len(question)>4000 and question.endswith("问题末行")
                reply="### 清单复查\n\n"+("库存核对完成，保留物料编码。\n\n"*900)+"完整回复末行"
                return self.reply(200,{"choices":[{"message":{"role":"assistant","content":reply},"finish_reason":"stop"}]})
            if roles and isinstance(question,list):
                from sheet_examples import QUESTION,QUESTION_AUTO,forms,inventory
                text=question[0]["text"]
                if text in (QUESTION,QUESTION_AUTO):
                    system=body["messages"][0]["content"]
                    inputs={row["function"]["name"]:row["function"]["parameters"] for row in body["tools"]}
                    assert "worksheets" in inputs["create_workbook"]["properties"] and "Excel 工作簿" in system
                    if text==QUESTION:
                        assert len(question)==3 and '"A2:A3"' in system and '"A1:G1"' in system
                        assert "shop_1688_ad_matrix" in inputs and "list_orders" not in inputs
                    else:assert len(question)==2 and '"header_row":1' in system
                    outputs=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                    if not outputs:
                        params=forms() if text==QUESTION else inventory()
                        call={"name":"create_workbook","arguments":json.dumps(params,ensure_ascii=False)}
                        msg=dict(role="assistant",content="",tool_calls=[dict(id="sample_xlsx",type="function",function=call)])
                        return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
                    assert outputs[-1]["success"],outputs[-1]
                    receipt=outputs[-1]["data"]["layout"]
                    if text==QUESTION:
                        assert "10 个公式" in receipt and "1 个合并区域" in receipt
                        reply="验收单金额合计 **209.50 元**，到货率 **85.71%**。库位卡已单独放在第二张工作表。"
                    else:
                        assert "3 列" in receipt and "合计" not in receipt
                        reply="已按原图保留三列，物料编码的前导零已保留。"
                    return self.reply(200,{"choices":[{"message":dict(role="assistant",content=reply),"finish_reason":"stop"}]})
            if roles and isinstance(question,list) and question[0]["text"]=="按我之前上传的图片格式导出 Excel":
                assert len(question)==4 and all(p["image_url"]["url"].startswith("data:image/jpeg;") for p in question[1:])
                system=body["messages"][0]["content"]
                assert "历史模板缩略图" in system and system.count('"header_fill"')==3
                data=[json.loads(m["content"])["data"] for m in body["messages"] if m["role"]=="tool"]
                if len(data)==2:
                    assert "3 张工作表" in data[1]["layout"] and data[1]["layout"].count("已纵向合并日期")==3
                    msg=dict(role="assistant",content="已按原图分成 **君如、智洁、君梦** 三张工作表，每张表的日期已合并。")
                    return self.reply(200,{"choices":[{"message":msg,"finish_reason":"stop"}]})
                stores=["君如","智洁","君梦"]
                tool="shop_1688_ad_matrix"
                params=dict(stores=stores,start="2026-12-15",end="2026-12-21")
                if data:
                    tool="create_workbook"
                    params=dict(title="分店广告监测表",columns=["店铺","日期","工具","消耗","点击次数","点击成本","询盘量","询盘转化率","询盘成本"],
                                rows=[[s,"12.15-12.21",r[2] if s=="君如" else r[1],r[4],r[6],r[8],r[9],r[10],r[11]]
                                      for s in stores for r in data[0]["rows"] if r[0]=="1688"+s])
                call={"name":tool,"arguments":json.dumps(params,ensure_ascii=False)}
                msg=dict(role="assistant",content="",tool_calls=[dict(id="file_"+tool,type="function",function=call)])
                return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
            if roles and isinstance(question,list) and question[0]["text"].startswith("请你按照表格要求依次填写"):
                assert len(question)==4
                reports=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                sequence=[("shop_1688_ad_matrix",dict(stores=["君如","智洁","君梦"],start="2026-12-15",end="2026-12-21")),
                          ("search_skills",dict(query="Excel")),
                          ("load_skill",dict(id="invalid-sheet-example")),
                          ("load_skill",dict(id="guide:xlsx"))]
                if len(reports)<len(sequence):
                    tool,params=sequence[len(reports)]
                    call={"name":tool,"arguments":json.dumps(params,ensure_ascii=False)}
                    if len(reports)<2:
                        self.send_response(200)
                        self.send_header("Content-Type","text/event-stream")
                        self.end_headers()
                        def frame(delta,finish=None):
                            obj=dict(choices=[dict(delta=delta,finish_reason=finish)])
                            self.wfile.write(("data: "+json.dumps(obj,ensure_ascii=False)+"\n\n").encode("utf-8"))
                            self.wfile.flush()
                        parts=(["按上传顺序","匹配三家店铺。"] if not reports else
                               ["按编号区分","同名方案。"])
                        frame(dict(reasoning_content="非公开模型内容占位"))
                        frame(dict(public_progress=parts[0]))
                        time.sleep(.4)
                        frame(dict(public_progress=parts[1]))
                        time.sleep(1.55 if reports else 1)
                        frame(dict(tool_calls=[dict(index=0,id="compare_sheets",type="function",function=call)]),"tool_calls")
                        return
                    msg=dict(role="assistant",content="",tool_calls=[dict(id="compare_sheets",type="function",function=call)])
                    return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls"}]})
                assert len(reports)==4 and not reports[2]["success"] and reports[3]["data"]["id"]=="xlsx"
                data=reports[0]["data"]
                rows={r[2]:r for r in data["rows"] if r[0]=="1688君如"}
                assert set(rows)=={"跨境9.2","SKA-个性化解决方案"}
                assert all(str(sid) in str(data["summary"]) for sid in (123001,123002))
                lines=["### 君如 · 同名方案核对","","| 工具 | 消耗 | 点击次数 | 点击成本 | 询盘量 | 询盘转化率 | 询盘成本 |",
                       "|---|---:|---:|---:|---:|---:|---:|"]
                for name in ("SKA-个性化解决方案","跨境9.2"):
                    r=rows[name]
                    lines.append(f"|{name if name.startswith('SKA') else 'SKA-'+name}|{r[4]:,.2f}|{r[6]}|{r[8]:.2f}|{r[9]}|{r[10]:.2%}|{r[11]:.2f}|")
                lines.extend(["","两项合计 **1,050.00 元**，共 **28 条询盘**。"])
                return self.reply(200,{"choices":[{"message":{"role":"assistant","content":"\n".join(lines)},"finish_reason":"stop"}]})
            if roles and isinstance(question,list) and question[0]["text"]=="请概括附件的主要内容。":
                assert len(question)==2
                image=question[1]["image_url"]["url"]
                assert image.startswith("data:image/jpeg;base64,") and 500000<len(image)<5600000
                return self.reply(200,{"choices":[{"message":{"role":"assistant","content":"已读取压缩后的大图。"},"finish_reason":"stop"}]})
            if roles and isinstance(question,list):
                assert question[0]=={"type":"text","text":"对比这三张投放截图，结合表格核对询盘量。"}
                assert all(p["type"]=="image_url" for p in question[1:])
                urls=[p["image_url"]["url"] for p in question[1:]]
                assert len(urls)==len(set(urls))==3
                assert [x.split(";")[0] for x in urls]==["data:image/png","data:image/jpeg","data:image/webp"]
                assert "图片1、文档1（CSV）、图片2、图片3" in body["messages"][0]["content"]
                results=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                msg=dict(role="assistant",content="")
                if not results:
                    msg["tool_calls"]=[dict(id="read_1",type="function",function={"name":"read_file","arguments":"{}"})]
                else:
                    assert len(results)==1 and "君如,12" in results[0]["data"]["text"]
                    msg["content"]="三张图和表格一致。君如 **12 条**、君梦 **8 条**、智洁 **6 条**，按店铺相加共 **26 条**。"
                return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls" if not results else "stop"}]})
            compare_ads="对比 12 月 19 日三家店的投放，给些建议"
            diagnosis="帮我诊断一下三家店铺，下一步应该怎么提高询盘量"
            shop_export="查询君如店铺2026年12.8-12.14的广告工具、消耗、点击次数、点击成本、询盘量、询盘转化率、询盘成本，绘图并制作 Excel"
            files_question="核对两份附件的询盘量，按店铺分别列出结果"
            if roles and question in ("查产品资料库里的示例型号","看一下君如的标志和产品资料","核对资料里的图片与链接",compare_ads,diagnosis,shop_export,files_question,"查询一下2026.12.20的询盘人数","1688君如的询盘详情","第一位买家聊了什么？","把9月各投放工具的消耗画个柱状图，给我 Excel。","附件中要核对哪个月？","生成九月广告监测表。"):
                exposed={t["function"]["name"] for t in body.get("tools",[])}
                results=[json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                msg={"role":"assistant","content":""}
                def ask_tool(name,**payload):
                    assert name in exposed
                    msg.setdefault("tool_calls",[]).append(dict(id="check_"+name,type="function",function={"name":name,"arguments":json.dumps(payload,ensure_ascii=False)}))
                if question=="查产品资料库里的示例型号":
                    assert "按产品名称和型号回答" in body["messages"][0]["content"]
                    if not results:ask_tool(next(n for n in exposed if n.startswith("jr_mcp_")),name_filter="保温水箱")
                    else:
                        assert results[0]["data"]["text"]=="模拟产品 · JR-100"
                        msg["content"]="保温水箱 · JR-100"
                elif question=="看一下君如的标志和产品资料":
                    assert "标准 Markdown" in body["messages"][0]["content"]
                    msg["content"]=('### 君如保温\n\n![君如标志](http://media.example.org:8082/i/2026/12/logo.png "君如保温")\n\n'
                                    '主营 **不锈钢水箱、保温管道** 和箱泵一体化设备。详细规格请看 [产品手册](https://docs.example.org/catalog?model=jr&year=2026)。\n\n'
                                    '| 产品 | 应用场景 |\n| :--- | :--- |\n| 不锈钢水箱 | 生活储水、消防供水 |\n| 保温管道 | 集中供热、热水输送 |\n\n'
                                    '> 选型前请先确认安装位置和可用空间。')
                elif question=="核对资料里的图片与链接":
                    msg["content"]=('厂区实拍一\n![厂区标志](http://media.example.org:8082/i/2026/12/one.png)\n\n'
                                    '厂区实拍二\n![示意图][ref]\n\n'
                                    '厂区实拍三\n[![产品图](https://gallery.example.net/a(3).png)](https://example.org/product)\n\n'
                                    '[ref]: https://gallery.example.net/%E5%90%9B.png "产品示意"\n\n'
                                    '- [x] 已核实\n- [ ] 待补充\n\n~~旧版~~ https://example.org/manual\n\n'
                                    '见注释[^1]\n\n[^1]: 仅在当前对话查看。\n\n'
                                    '[无效协议](javascript:alert%281%29) <script>window.fakeInjection=true</script>\n\n'
                                    '![图片已失效](https://gallery.example.net/unavailable.png)\n\n'
                                    '~~~md\n![示例](https://example.org/ignored.png)\n~~~')
                elif question==diagnosis:
                    window={"start":"2026-12-14","end":"2026-12-20"}
                    if not results:
                        ask_tool("shop_1688_ad_compare",**window)
                        ask_tool("shop_1688_ad_matrix",**window)
                        ask_tool("shop_1688_source_compare",days=7)
                        ask_tool("shop_1688_inquiry_compare",date="2026-12-20")
                    elif len(results)==4:
                        for shop in ("君如","君梦","智洁"):
                            for action in ("ad_items","ad_keywords"):
                                ask_tool("shop_1688_"+action,store=shop,**window)
                    elif len(results)==10:
                        for shop in ("君如","君梦","智洁"):
                            ask_tool("shop_1688_ad_plans",store=shop,**window)
                    elif len(results)==13:
                        ask_tool("shop_1688_ad_waste",store="君如",dimension="plan",**window)
                    else:
                        assert len(results)==14 and all(r["success"] for r in results)
                        msg["content"]=("**先复查有消耗却没有询盘的计划。**\n\n"
                            "12 月 14 日至 20 日，三店共获得 **21 条广告询盘**，按各店相加，未跨店去重。"
                            "君如的保温工程计划花费 15.31 元，没有获得询盘。建议先核对引流词和商品规格，再调整出价。")
                elif question==shop_export:
                    if not results:
                        for name in ("shop_1688_ad_compare","shop_1688_ad_matrix"):
                            ask_tool(name,stores=["君如"],start="2026-12-08",end="2026-12-14")
                    elif len(results)==2:
                        table=results[1]["data"]
                        assert table["total"]==2 and table["window"]=="2026-12-08 至 2026-12-14"
                        fields=["计划名称","消耗","点击","平均点击成本","询盘","询盘转化率","询盘成本"]
                        rows=[[r[table["columns"].index(k)] for k in fields] for r in table["rows"]]
                        ask_tool("draw_chart",columns=["广告工具","消耗","点击次数","点击成本","询盘量","询盘转化率","询盘成本"],
                                 rows=rows,x="广告工具",y="消耗",kind="bar",title="君如 12 月 8 日至 14 日广告消耗")
                    else:
                        assert results[-1]["data"]["created"]
                        msg["content"]="12 月 8 日至 14 日，君如店广告消耗 **95.45 元**，获得 **4 条广告询盘**。下方的 Excel 包含 7 列明细和柱状图。"
                elif question==compare_ads:
                    if not results:ask_tool("shop_1688_ad_compare",start="2026-12-19",end="2026-12-19")
                    else:msg["content"]=ad_comparison(results[0]["data"])
                elif question=="第一位买家聊了什么？":
                    buyer="云海采购01"
                    if not results:ask_tool("shop_1688_inquiry_details",view="messages",buyer_index=1)
                    else:
                        data=results[0]["data"]
                        assert data["action"]=="inquiry_messages" and len(data["rows"])==3
                        assert all(r[0]==buyer for r in data["rows"])
                        msg["content"]="买家 `"+buyer+"` 询问了库存。\n\n"+'\n\n'.join(f"{r[1]}　{r[3]}　{r[-1]}" for r in data["rows"][1:])
                elif question in ("查询一下2026.12.20的询盘人数","1688君如的询盘详情"):
                    assert not {"inquiry_summary","list_inquiries","sales_summary","run_python"}&exposed
                    count=question.startswith("查询")
                    if not results:
                        if count:ask_tool("shop_1688_inquiry_compare",date="2026-12-20")
                        else:ask_tool("shop_1688_inquiry_details",store="君如")
                    else:
                        data=results[0]["data"]
                        assert data["window"]=="2026-12-20"
                        if count:
                            assert "云海采购" not in str(data)
                            assert data["summary"][0]["value"]==13
                            msg["content"]="12 月 20 日，三家店分别去重后合计 **13 个买家账号**，没有跨店去重。平台询盘数为 15。"
                        else:
                            assert data["total"]==5 and data["store"]=="1688君如"
                            assert data["columns"][0]=="旺旺账号" and "13800000000" not in str(data)
                            msg["content"]="**君如 · 12 月 20 日**\n\n按对话和 CRM 核对到 **5 个买家账号**，平台汇总的询盘数为 6。\n\n| 旺旺账号 | 首条消息 | 买家消息 | 店铺回复 |\n|---|---|---:|---:|\n"+"\n".join(f"| `{r[0]}` | {r[1]} | {r[3]} | {r[4]} |" for r in data["rows"])
                elif question.startswith("生成九月"):
                    if not results:ask_tool("accio_ad_monitor",month="2027-09")
                    else:
                        assert results[0]["data"]["created"] and "1335.00" in results[0]["data"]["summary"]
                        assert "file_id" not in str(results)
                        msg["content"]="已汇总 **3 个投放工具**，工作簿包含成本与转化率公式。"
                elif question==files_question:
                    assert "read_file" in exposed and "list_files" not in exposed
                    if not results:
                        ask_tool("read_file",attachment=1)
                        ask_tool("read_file",attachment=2)
                    else:
                        assert len(results)==2 and "君如,12" in results[0]["data"]["text"] and "君梦询盘量 8 条" in results[1]["data"]["text"]
                        msg["content"]="两份附件的询盘量分别为君如 12 条，君梦 8 条。"
                elif question.startswith("附件"):
                    if not results:ask_tool("read_file")
                    else:
                        assert results[-1]["data"]["text"]=="请核对八月广告计划。"
                        msg["content"]="附件写的是 **八月**。"
                elif not results:
                    assert "read_file" not in exposed
                    ask_tool("ad_cost_by_tool",month="2027-09")
                elif len(results)==1:
                    data=results[0]["data"]
                    assert data["total"]==3 and sum(r[1] for r in data["rows"])==1335
                    assert "全站推店" not in str(data)
                    ask_tool("draw_chart",month="2027-09",dataset="ad_tools",x="投放工具",y="广告消耗",kind="bar",title="9 月投放工具消耗对比")
                else:
                    assert results[-1]["data"]["created"] and "file_id" not in results[-1]["data"]
                    msg["content"]="9 月广告消耗 **1,335 元**。三个工具的消耗已放进同一张图，明细在工作簿里。"
                return self.reply(200,{"choices":[{"message":msg,"finish_reason":"tool_calls" if "tool_calls" in msg else "stop"}]})
            if roles and question=="我能核对什么？":
                exposed={t["function"]["name"] for t in body.get("tools",[])}
                # Controlled response lists the actual tool set, so the browser can compare
                # it to this role's allowed scope, independently of page navigation.
                content="、".join(sorted(exposed)) or "没有业务表"
                return self.reply(200,{"choices":[{"message":{"role":"assistant","content":content}}]})
            q1="2027年9月云川环保科技的订单和回款情况"
            q2="还有多少没收？"
            q3="上个月呢？"
            annual="云川环保科技2027年全年回款了多少？"
            entry_question="林晓今天的录单信息"
            background=roles and question in ("核对三店的广告询盘","哪家店值得先跟进？","核对本月待收款")
            if isinstance(question,str) and (background or question in (q1,q2,q3,annual,entry_question,"演示中途停止")):
                messages=body["messages"]
                facts=[json.loads(m["content"]) for m in messages if m["role"]=="tool"]
                payload=json.dumps(facts,ensure_ascii=False)
                if any(x in payload for x in ("云川环保科技","JR-2709-006","EX-R09","C08","328000.00","486000.00")):
                    return self.reply(400,{"error":"unexpected row data"})
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream")
                self.end_headers()
                def chunk(data,finish=None):
                    obj=dict(choices=[dict(delta=data,finish_reason=finish)])
                    self.wfile.write(("data: "+json.dumps(obj,ensure_ascii=False)+"\n\n").encode("utf-8"))
                    self.wfile.flush()
                def request(name,args,idx=0):
                    assert any(t["function"]["name"]==name for t in body.get("tools",[]))
                    return dict(index=idx,function=dict(name=name,arguments=json.dumps(args,ensure_ascii=False)))
                try:
                    if background:
                        if question!="核对本月待收款" and not facts:
                            chunk(dict(tool_calls=[request("shop_1688_ad_compare",dict(start="2026-12-19",end="2026-12-19"))]),"tool_calls")
                        else:
                            resume_chat.clear()
                            if question=="核对本月待收款":
                                intro,answer="正在核对待收款。","已核对内部台账。"
                            else:
                                assert facts[0]["success"]
                                intro="三店投放数据已查到，正在核对询盘。"
                                answer="建议先联系智洁的买家。" if question.startswith("哪家") else "三店共 21 条广告询盘，未跨店去重。"
                            chunk(dict(content=intro))
                            assert resume_chat.wait(25)
                            chunk(dict(content=answer),"stop")
                    elif question=="演示中途停止":
                        assert not any(q1 in m["content"] for m in messages)
                        calls.append("cancel")
                        chunk(dict(content="这条回复可以中途停止。"))
                        time.sleep(2)
                        chunk(dict(content="不应在停止后显示。"),"stop")
                    elif question==entry_question and chat_only:
                        from backend.core import day
                        period=dict(start=day(),end=day(),date_basis="entered")
                        if "tools" not in body:
                            # Reproduce a provider emitting a fourth tool packet in
                            # a text-only final turn. No untrusted packet may render.
                            assert not facts and "12500.00" in messages[0]["content"]
                            assert "模拟录单甲" not in str(messages) and "DEMO-ENTRY-" not in str(messages)
                            calls.append("entry-finish")
                            chunk(dict(content="<｜DS"))
                            chunk(dict(content='ML｜calls><｜DSML｜invoke name="list_orders"></｜DSML｜invoke></｜DSML｜calls>'),"stop")
                        elif not facts:
                            calls.append("entry-person")
                            chunk(dict(tool_calls=[request("find_subjects",dict(query="林晓"))]),"tool_calls")
                        elif len(facts)==1:
                            assert facts[0]["success"] and facts[0]["data"]["total"]==1
                            calls.append("entry-list")
                            chunk(dict(public_progress="按首次录入时间核对订单。"))
                            time.sleep(1.45)
                            chunk(dict(tool_calls=[request("list_orders",period)]),"tool_calls")
                        else:
                            assert facts[1]["data"]["delegated_count"]==2 and facts[1]["data"]["entry_amount"]=="12500.00"
                            calls.append("entry-status")
                            chunk(dict(public_progress="正在核对各审核状态。"))
                            time.sleep(1.2)
                            chunk(dict(tool_calls=[request("list_orders",{"status":"待审核"}),
                                request("list_orders",{"status":"已退回"},1)]),"tool_calls")
                    elif question==annual:
                        if not facts:
                            calls.append("identify")
                            chunk(dict(tool_calls=[request("find_subjects",dict(query="云川环保科技"))]),"tool_calls")
                        elif len(facts)==1:
                            assert facts[0]["success"] and facts[0]["tool"]=="find_subjects"
                            assert facts[0]["data"]["items"][0]["label"]=="【客户1】"
                            calls.append("packet")
                            wire=('<｜DSML｜calls><｜DSML｜invoke name="cash_summary">'
                                  '<｜DSML｜parameter name="customer" string="true">【客户1】</｜DSML｜parameter>'
                                  '<｜DSML｜parameter name="end" string="true">2027-12-31</｜DSML｜parameter>'
                                  '<｜DSML｜parameter name="start" string="true">2027-01-01</｜DSML｜parameter>'
                                  '<｜DSML｜parameter name="subject" string="true">云川环保科技</｜DSML｜parameter>'
                                  '</｜DSML｜invoke></｜DSML｜calls>')
                            for pos in range(0,len(wire),3):
                                chunk(dict(content=wire[pos:pos+3]))
                            chunk({},"stop")
                        else:
                            assert len(facts)==2 and facts[1]["success"]
                            cash=facts[1]["data"]
                            assert cash["scoped"] and cash["start"]=="2027-01-01" and cash["end"]=="2027-12-31"
                            assert cash["net_received"]=="48000.00" and cash["total"]==1
                            calls.append("yearly")
                            chunk(dict(content="【客户1】2027 年共收到 1 笔回款，"))
                            chunk(dict(content="合计 **4.8 万元**。"),"stop")
                    elif question==q1 and not facts:
                        calls.append("start")
                        chunk(dict(reasoning_content="非公开内容占位"))
                        chunk(dict(content="【进"))
                        chunk(dict(content="度】先核对签约订单"))
                        time.sleep(.52)
                        chunk(dict(content="，再查看到账记录。\n"))
                        time.sleep(.62)
                        chunk(dict(tool_calls=[request("list_orders",{"subject":"云川环保科技","month":"2027-09","date_basis":"signed","progress":"核对签约订单"}),
                            request("list_payments",{"subject":"云川环保科技","progress":"查看到账记录"},1)]),"tool_calls")
                    elif question==q1:
                        assert "48000.00" in payload and "128000.00" in payload and "80000.00" in payload
                        calls.append("explain")
                        chunk(dict(public_progress="正在整理订单和回款。"))
                        time.sleep(.95)
                        chunk(dict(content="云川环保科技 9 月签了 **12.8 万元**，"))
                        time.sleep(1.2)
                        chunk(dict(content="已收 **4.8 万元**，还差 **8 万元**。\n\n"))
                        chunk(dict(content="| 合同号 | 签约日 | 到账日 | 未收 |\n| --- | --- | --- | --- |\n| 【合"))
                        chunk(dict(content="同1】 | 9 月 26 日 | 9 月 28 日 | 80,000 元 |"),"stop")
                    elif not facts:
                        assert any(q1==m["content"] for m in messages)
                        args={} if question==q2 else {"month":"2027-08"}
                        calls.append("follow")
                        chunk(dict(tool_calls=[request("receivables",args)]),"tool_calls")
                    else:
                        calls.append("followed")
                        if question==q2:
                            assert facts[0]["data"]["receivable"]=="80000.00"
                            chunk(dict(content="算上往期，这家客户还有 **8 万元** 未收。"),"stop")
                        else:
                            assert facts[0]["data"]["total"]==0 and facts[0]["data"]["end"]=="2027-08-31"
                            chunk(dict(content="截至 8 月底，这家客户没有未收款。"),"stop")
                    self.wfile.write(b"data: [DONE]\n\n")
                except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
                    pass
                return
            kind, row = fixture_for(body["messages"])
            if kind is None:
                return self.reply(422, {"error": "Unknown test fixture"})
            if kind=="slip" and isinstance(question,list):
                assert len(question)==3 and all(p["type"]=="image_url" for p in question[1:])
                assert "第二份材料仅作核对" in question[0]["text"]
            calls.append(kind)
            content = json.dumps({"kind": kind, "records": [row]}, ensure_ascii=False)
            self.reply(200, {"choices": [{"message": {"role": "assistant", "content": content}}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as api:
        thread = threading.Thread(target=api.serve_forever, daemon=True)
        thread.start()
        try:
            yield {"baseUrl": f"http://127.0.0.1:{api.server_port}/v1", "apiKey": api_key}
            expected=["start","explain","follow","followed","follow","followed","identify","packet","yearly","cancel"]
            if chat_only:expected[-1:-1]=["entry-person","entry-list","entry-status","entry-finish"]
            else:expected+=["order","inquiry","slip"]
            if not roles and ((not chat_only and "models" not in calls) or [k for k in calls if k!="models"]!=expected):
                raise RuntimeError("The expected model discovery and extraction calls were not received.")
        finally:
            api.shutdown()
            thread.join(5)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--workbench",action="store_true",help="Exercise operations, private files, charts and Excel downloads")
    cli.add_argument("--live-skills",action="store_true",help="Opt in to the configured Netcatty offline skills worker for synthetic workbench fixtures")
    cli.add_argument("--roles",action="store_true",help="Exercise seven role profiles across a single order")
    cli.add_argument("--chat-only",action="store_true",help="Only run the isolated model chat flow")
    cli.add_argument("--screenshots", type=Path, help="Save JPEG previews to an empty directory")
    cli.add_argument("--agents",action="store_true",help="Isolated chat execution and workspaces")
    cli.add_argument("--workspace",action="store_true",help="Check the responsive workspace and guarded writes")
    args = cli.parse_args()
    if args.workspace or args.agents:args.roles=True
    if args.live_skills and not args.workbench:cli.error("--live-skills requires --workbench")
    if not (ROOT / "web/dist/index.html").is_file():
        cli.error("Build the frontend before running browser checks.")
    output = []
    if args.screenshots:
        dest = args.screenshots.resolve()
        dest.mkdir(parents=True, exist_ok=True)
        if any(dest.iterdir()):
            cli.error("Choose an empty output directory.")
        output = [str(dest)]
    with tempfile.TemporaryDirectory(prefix="junru-ui-") as tmp:
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(ROOT))
        from backend.runtime import apply_local_profile
        apply_local_profile()
        os.environ.update(
            JUNRU_SQLITE="sample",
            JUNRU_HOME=tmp,
            JUNRU_TRIAL="1",
            JUNRU_PORT=str(PORT),
        )
        import uvicorn
        from backend import auth, db, config
        from backend.app import app

        if (db.use_mysql() or db.engine.dialect.name != "sqlite" or config.HOME != Path(tmp)
                or Path(db.engine.url.database).resolve().parent != Path(tmp).resolve()):
            raise RuntimeError("Disposable SQLite profile required.")
        # Give browser assertions a deterministic window in which each real
        # read is in flight, even on an extremely fast loopback database.
        import asyncio
        from backend import chat
        query=chat.query_one
        async def paced_query(turn,name,params,*,execution=None):
            if turn.text=="2027年9月云川环保科技的订单和回款情况":
                await asyncio.sleep(.65)
            if turn.shop and turn.text.startswith("帮我诊断一下三家店铺") and name in (
                "shop_1688_ad_compare","shop_1688_ad_matrix","shop_1688_source_compare"):
                await asyncio.sleep({"shop_1688_ad_compare":2.8,"shop_1688_ad_matrix":4.5,"shop_1688_source_compare":5.9}[name])
            return await query(turn,name,params,execution=execution)
        chat.query_one=paced_query
        env = os.environ.copy()
        if args.roles:
            from backend import cloud
            def test_compute(task):
                if args.agents and task.get("action")=="shell":
                    # The production VM transport receives a compressed job
                    # envelope instead of the removed cloud-python payload.
                    request=json.loads(zlib.decompress(base64.b64decode(task["payload"])))
                    script=request["files"][".junru_inline.py"]
                    output=subprocess.run([sys.executable,"-IBS","-X","utf8","-c",script],
                        input=json.dumps(request["input"],ensure_ascii=False).encode(),
                        capture_output=True,timeout=10)
                    return dict(exit_code=output.returncode,output=output.stdout.decode(),
                                files=[],stderr=output.stderr.decode(),success=output.returncode==0)
                if args.agents and task.get("action")=="project":
                    from developer_fixture import fixed_job
                    return fixed_job(task)
                if args.agents and task.get("entry")=="program":
                    from backend import programs
                    if task["code"]!=programs.RUNTIME or task["data"]["source"]!=DEMO_PNG:
                        raise ValueError("Unexpected fixture")
                    result=subprocess.run([sys.executable,"-IBS","-X","utf8","-c",
                        "import json,sys\ndata=json.load(sys.stdin)\n"+programs.RUNTIME],input=json.dumps(task["data"]).encode(),
                        capture_output=True,timeout=5,check=True)
                    return dict(stdout=result.stdout.decode(),engine="cloud-python")
                if task.get("code")!=DEMO_GROUP or task.get("entry")!="tables":
                    raise ValueError("Only the fixed local test program is supported")
                program="import sys,json\ndata=json.load(sys.stdin)\n"+DEMO_GROUP
                result=subprocess.run([sys.executable,"-IBS","-c",program],input=json.dumps(task["data"]).encode(),
                                      capture_output=True,timeout=5,check=True)
                return dict(stdout=result.stdout.decode(),engine="cloud-python")
            cloud.request=test_compute
        if args.live_skills:
            from backend import cloud
            profile=config.read_secret(Path(os.environ["LOCALAPPDATA"])/"Junru"/"Workspace"/cloud.PROFILE)
            def approved_only(task):
                if args.roles and task.get("code")==DEMO_GROUP:return test_compute(task)
                if task.get("action")!="approved":raise ValueError("Only pinned skill tests are permitted")
                return asyncio.run(asyncio.wait_for(cloud.exchange(json.dumps(task,ensure_ascii=False).encode(),profile),65))
            cloud.request=approved_only
            env["TEST_JUNRU_SKILLS"]="yes"
        bundled = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules"
        if bundled.is_dir():
            env.setdefault("NODE_PATH", str(bundled))
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="error",
                           access_log=False, proxy_headers=False)
        )
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", PORT))
            def serve_fixture():
                # Chrome can reset a cancelled stream. Windows' proactor sometimes
                # misses connection_lost on that reset and pins the temporary DB.
                if sys.platform=="win32":
                    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                        runner.run(server.serve(sockets=[listener]))
                else:
                    server.run(sockets=[listener])
            thread = threading.Thread(target=serve_fixture, daemon=True)
            thread.start()
            try:
                start = time.monotonic()
                while not server.started:
                    if not thread.is_alive() or time.monotonic() - start > 120:
                        raise RuntimeError("Temporary application did not start.")
                    time.sleep(0.03)
                # Same simulated sales customer contacted two shops in a prior year.
                from backend import trading,admin
                from backend.models import User
                temporary=secrets.token_urlsafe(26)
                with db.write() as (s,ws):
                    operator=s.get(User,"P01")
                    operator.pw_hash=admin.check_password(temporary)
                    for date,shop in (("2025-12-18","1688君如"),("2025-12-22","1688君梦")):
                        rec=trading.add_inquiry(s,operator,dict(date=date,account="苏州远山环保有限公司",
                            platform=shop,team="一组",owner_id="S01",phone=""),"manual")
                        s.flush()
                members={}
                if args.agents:
                    from scripts.register_repository import register
                    from developer_fixture import FILES
                    register("计算服务示例",["U0"],"e219613b"+"d"*32,FILES)
                if args.chat_only:
                    from datetime import date,timedelta
                    from backend.core import day
                    signed=(date.fromisoformat(day())-timedelta(days=2)).isoformat()
                    with db.write() as (s,ws):
                        owner=s.get(User,"U0")
                        for seq,label,amount in (("A","模拟录单甲","5000"),("B","模拟录单乙","7500")):
                            row=trading.new_sale(s,owner,dict(number="DEMO-ENTRY-"+seq,signed_on=signed,
                                owner_id="S01",unit=label,name=label,channel="线下开发",
                                category="首购",amount=amount,lines=[dict(product="方形",amount=amount)]),"manual")
                            s.flush()
                            trading.review(s,owner,dict(id=row["id"],decision="approve",version=1))
                            s.flush()
                if args.roles:
                    from commerce_fixture import Sample
                    from backend import commerce,config,inquiry_images,agent_space,remote_mcp,chat_media
                    import base64
                    def demo_image(text):
                        assert text=="https://img.alicdn.com/imgextra/demo/junru-logo.jpg?sample=1&preview=standalone"
                        return {"mime":"image/png","base64":base64.b64encode((ROOT/"web/public/junru-icon.png").read_bytes()).decode("ascii")}
                    inquiry_images.load=demo_image
                    async def demo_markdown_image(source):
                        if source=="https://gallery.example.net/unavailable.png":
                            from backend.core import Rule
                            raise Rule("图片已失效",502)
                        assert source in ("http://media.example.org:8082/i/2026/12/logo.png","http://media.example.org:8082/i/2026/12/one.png",
                                          "https://gallery.example.net/a(3).png","https://gallery.example.net/%E5%90%9B.png")
                        return (ROOT/"web/public/junru-logo.png").read_bytes(),"image/png"
                    chat_media.load=demo_markdown_image
                    config.write_private(remote_mcp.LOCAL_ROUTES,json.dumps({"origins":["http://example.com:8090"]}).encode())
                    async def demo_transport(config,call=None,*,before_call=None):
                        if args.agents and config["url"]=="https://example.org/faq":
                            if call is None:return [
                                dict(name="list_knowledge_bases",description="列出可访问资料库",readonly=True,schema=dict(type="object",properties={})),
                                dict(name="search_knowledge",description="检索资料正文",readonly=True,schema=dict(type="object",properties=dict(query=dict(type="string")),required=["query"]))]
                            spec,params=call
                            await before_call()
                            if spec["name"]=="list_knowledge_bases":result=[dict(id="support",name="客户服务问答")]
                            elif "销售" in params["query"]:result=[dict(content="专职售前顾问负责客户咨询。")]
                            else:result=[dict(content="可提供现场安装服务，费用按项目所在地和施工条件报价。")]
                            return dict(source=config["name"],method=spec["name"],text=json.dumps(result,ensure_ascii=False),truncated=False)
                        assert config["url"] in ("https://example.com/mcp","http://example.org:8090/mcp/public",
                                                 "http://example.com:8090/mcp/12345678-1234-4000-8000-abcdabcdabcd")
                        assert config["token"]=="sample-credential"
                        if call:
                            spec,params=call
                            assert spec["name"]=="lookup" and params==dict(name_filter="保温水箱")
                            assert config["transport"]=="local"
                            await before_call()
                            return dict(source=config["name"],method="lookup",text="模拟产品 · JR-100",truncated=False)
                        return [dict(name="lookup",description="按产品名称查询型号、规格和材质。",readonly=True,
                            schema=dict(type="object",properties=dict(name_filter=dict(type="string")),required=["name_filter"])),
                            dict(name="manual",description="查询安装说明和交付资料。",readonly=True,
                            schema=dict(type="object",properties={}))]
                    remote_mcp.exchange=demo_transport
                    sample=Sample()
                    sample.message_examples=True
                    sample.ska_examples=True
                    sample.install()
                    if args.agents:
                        from backend import shop_registry as reg
                        sample.tools.extend(dict(name=k,schema=reg.READS[k].schema(),description="模拟企业资料",
                                            readonly=False,store_scoped=True) for k in (reg.SEARCH,reg.CHECK))
                        def fixture_rpc(op,**d):
                            if op=="call" and d.get("name")==reg.SEARCH:
                                return dict(data=dict(items=[dict(ent_name="合成工业设备有限公司",social_credit_code="91340100MA12345678",ent_status="在业")]))
                            if op=="call" and d.get("name")==reg.CHECK:
                                return dict(data=dict(status="partial",dimensions=dict(basic=dict(status="success",data=dict(established="2018-01-01")),enforcement=dict(status="empty"))))
                            return sample.dispatch(op,**d)
                        commerce.rpc=fixture_rpc
                    sample.active=True
                    commerce.sync(auto=True)
                    for shop in ("1688君如","1688君梦","1688智洁"):
                        commerce.manage(shop,commerce.load()["version"],"share",shared=True)
                    demo_playbooks=[dict(id="1688-daily-new-inquiry-customers",title="店铺询盘核对",summary="当日买家与 CRM",
                                        category="1688",mode="mapped",guide="按店铺逐家核对。",tools=[]),
                                    dict(id="nonshop",title="内部技能",summary="内部技能",category="其他",mode="guide",guide="示例",tools=[])]
                    (config.HOME/"playbooks.json").write_text(json.dumps(demo_playbooks,ensure_ascii=False),encoding="utf8")
                    with db.write() as (s,ws):
                        manager=s.get(User,"U0")
                        support=User(id="A01",name="测试管理员",username="role-admin",team="技术组",department_id="management",role="admin")
                        s.add(support)
                        s.flush()
                        if args.agents:
                            # This browser case verifies a real no-ledger role. The owner
                            # (including one-turn ERP opt-in) is tested in test_customer_knowledge.
                            current=ws.options.get("assistants",{})
                            users=current.get("users",{})
                            opts=users.get(support.id,{}) | {"playbooks":True}
                            ws.options=ws.options | {"assistants":current | {"users":users | {support.id:opts}}}
                            conn=dict(kind="mcp",name="公司知识库",url="https://example.org/faq",token="")
                            proof=asyncio.run(remote_mcp.probe(support.id,agent_space.connection(conn,None)))
                            svc=agent_space.save(s,support,dict(conn,probe=proof["probe"]))
                            bound=agent_space.save(s,support,dict(kind="skill",channel="chat",name="公司知识库查询攻略",auto=False,
                                description="按公司客服资料答复。",content="先读客服问答，再补充产品资料。不要用资料清单当依据。"))
                            agent_space.save(s,support,dict(kind="agent",channel="chat",name="客服问答助手",description="客户咨询",
                                content="基于公司知识库的客服问答智能体",skills=[bound["id"]],
                                connections={svc["id"]:["list_knowledge_bases","search_knowledge"]}))
                        demo=dict(name="1688 投放方案核对",channel="agent1688",auto=True,tools=[],
                                            description="核对广告投放和同名方案，分店列出消耗、点击和询盘。",
                                            content="君如的「跨境9.2」是方案 ID 123001，2026-09-01 创建，2026-09-02 开始。\n"
                                                    "君如的「SKA-个性化解决方案」是方案 ID 123002，2026-08-29 创建，2026-08-31 开始。\n\n"
                                                    "按用户要求的日期和顺序分店核对。未写日期时用最近七个完整自然日。\n"
                                                    "先列工具、消耗、点击次数、点击成本、询盘量、询盘转化率和询盘成本，再给建议。\n"
                                                    "按编号区分同名方案，不含联营。未能核对的日期请单列，不把缺失当零。")
                        agent_space.save(s,manager,dict(demo,kind="skill",global_item=True,roles=["ops","manager","owner"]))
                        for key in ("S01","S02","P01","L01","F01","B01","A01","U0"):
                            usr=s.get(User,key)
                            if key=="U0":usr.username="admin"
                            secret=secrets.token_urlsafe(22)
                            usr.pw_hash=admin.check_password(secret)
                            usr.must_change=False
                            members[key]={"username":usr.username,"password":secret}
                        trading.new_sale(s,s.get(User,"S01"),dict(number="ROLE-AUG-PENDING",signed_on="2027-08-22",
                            owner_id="S01",unit="模拟待审单位",name="模拟待审单位",channel="线下开发",
                            category="首购",amount="100.00",lines=[dict(product="管道",amount="100.00")]),"manual")
                if args.workbench:
                    from commerce_fixture import Sample
                    Sample().install()
                    from backend.config import HOME
                    from backend import finance,operations
                    from backend.models import Sale
                    with db.write() as (s,ws):
                        operations.write_new(s,s.get(User,"U0"),dict(kind="ad",store="1688君如联营",month="2027-09",
                            start="2027-09-01",end="2027-09-07",tool="联营",spend=13500,clicks=62,leads=3,note="已停用历史样例"))
                        contract=s.get(Sale,"O09")
                        finance.change_sale(s,s.get(User,"U0"),dict(id=contract.id,version=contract.version,direction="减少",
                            effective_on="2027-10-01",amount="1065.43",reason="模拟调整"))
                    catalog=[dict(id="ad-spend-planner",title="广告预算规划",summary="对照广告预算和实际投入",
                        mode="mapped",category="广告营销",guide="核对当前店铺的投放消耗。",tools=["ad_monitor"])]
                    from openpyxl import Workbook
                    audit=Workbook();audit.active.title="汇总"
                    for addr,formula in {"A2":"=本月!A1","B2":"=历史停!B1","C3":"=缺失!C1","D4":"=#REF!"}.items():audit.active[addr]=formula
                    audit.create_sheet("本月")["A1"]=1250
                    audit.create_sheet("历史停")["B1"]="=#REF!"
                    audit.create_sheet("隐藏").sheet_state="hidden"
                    test_book=HOME/"sample-check.xlsx"
                    audit.save(test_book)
                    env["TEST_JUNRU_REVIEW"]=str(test_book)
                    catalog.extend([
                        dict(id="xlsx",title="Excel 工作簿",summary="检查工作簿",
                           category="分析报表",mode="mapped",guide="检查错误引用。",tools=["create_workbook"]),
                        dict(id="1688-ads-plan-monitor",title="广告投放监测",summary="按投放工具生成工作簿",
                           category="1688",mode="mapped",guide="核对投放明细。",tools=["ad_monitor"]),
                        dict(id="1688-daily-new-inquiry-customers",title="每日新增询盘核对",summary="复核新客和历史复询",
                           category="1688",mode="mapped",guide="仅核对，不改台账。",tools=["list_inquiries"])])
                    if args.workbench:
                        methods={"get_traffic_structure":dict(mode="read",scoped=True,title="查询商品访客来源"),
                                 "1688_publish_product_draft_save":dict(mode="review",scoped=True,title="将商品保存到店铺草稿")}
                        catalog.append(dict(id="1688-ai-product-publish",title="模拟发品",summary="准备商品信息和草稿",
                                            category="1688",mode="dependency",guide="先核对商品。",tools=[],references=list(methods)))
                        (HOME/"accio-official.json").write_text(json.dumps(dict(methods=methods,items=[]),ensure_ascii=False),encoding="utf8")
                    (HOME/"playbooks.json").write_text(json.dumps(catalog,ensure_ascii=False),encoding="utf8")
                with mock_provider(args.chat_only,args.roles or args.workbench) as settings:
                    if args.chat_only or args.roles or args.workbench:
                        env["TEST_JUNRU_CHAT"]="yes"
                        with db.write() as (s,ws):
                            owner=s.get(User,"U0")
                            provider=admin.save_provider(s,owner,dict(name="回环模拟",base_url=settings["baseUrl"],
                                api_key=settings["apiKey"],models=["demo-1"],vision=True))
                            s.flush()
                            admin.set_policy(s,owner,dict(scope="global",version=1,mode="remote",
                                model="demo-1",provider_id=provider["id"]))
                    stdin = json.dumps({"ticket": auth.issue_ticket(), "testOperator":temporary,
                                        "secondId":rec["id"],"members":members,**settings}).encode("utf-8")
                    check = subprocess.run(
                        ["node", str(ROOT / ("tests/ui_agents.cjs" if args.agents else "tests/ui_workspace.cjs" if args.workspace else "tests/ui_workbench.cjs" if args.workbench else "tests/ui_roles.cjs" if args.roles else "tests/ui_flow.cjs")), *output],
                        cwd=ROOT, env=env, input=stdin, timeout=480,
                    )
                    if check.returncode:
                        raise SystemExit(check.returncode)
            finally:
                server.should_exit = True
                thread.join(timeout=10)
                if thread.is_alive():
                    raise RuntimeError("Temporary application did not stop.")
                db.engine.dispose()


if __name__ == "__main__":
    main()
