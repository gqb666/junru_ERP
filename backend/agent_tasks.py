"""Turn-local inputs and delivery checks for model-authored analyses."""
import re

from . import config
from .core import need
from agent.extended_schemas import WRITES

GUIDANCE = """遇到批量、跨对象或多步骤任务，先按本轮原话判断要交付哪些结果、每项需要哪些字段、数据和文件。自行选择工具。能一次查询就一次取全，相互独立的读取可并发。
需要去重、关联、匹配、逐行校验、分组、比较、换算、补列或重排时，可主动为这次问题编写并运行 Python，不需要用户专门要求写代码。方法、分组和表格随本次需求决定。简单问题直接答。脚本只处理提供的数据，不能替代查数、授权或代替用户执行业务写入。
运行后对照原问题逐项检查范围、行数、空值、单位、合计、明细和文件。报错先看错误与输入字段，修改脚本重算，复用已取数据。只补缺少的部分，勿重复提交文件或外部操作。用户同时要明细和汇总时，正文要有实际明细，数量多时给前几行及完整入口，文件须包含全量所需明细。没有匹配、来源不全、缺权限或未成功的项目分别说清，不能只答已完成。"""


def results(records,*,queries_only=False):
    """Exactly the successful read projections the model saw. No raw job data."""
    facts=[]
    for entry in records:
        name=entry["tool"]
        result=entry["result"]
        if not result.get("success") or "data" not in result:continue
        if name in WRITES|{"task_plan","execute_script","inspect_tables","prepare_business_draft","remember_preference",
                            "search_capabilities","batch_read_tools","project_edit","project_export","project_files"}:continue
        if name in ("project_command","project_shell") and (queries_only or not result["data"].get("passed")):continue
        if name=="delegate_tasks":
            for work in result["data"].get("assignments",()):
                for row in work.get("facts",()):
                    if row.get("tool")=="project_files":continue
                    if row["data"].get("action")!="inquiry_messages" and row not in facts:facts.append(row)
        elif result["data"].get("action")!="inquiry_messages":facts.append(dict(tool=name,data=result["data"]))
    need(facts,"本轮还没有成功的读取结果，请先获取所需数据。",422,"BATCH_INPUT")
    return facts


def with_results(args,records):
    if "use_results" not in args:return args
    args=dict(args)
    use=args.pop("use_results")
    need(type(use) is bool and not (use and "data_json" in args),"请选择一种计算输入。",422,"BATCH_INPUT")
    if use:
        data=config.serialize(results(records))
        need(len(data)<=64000,"本轮读取内容较长，改用 data_json 只传本次需要的字段。",422,"BATCH_INPUT")
        args["data_json"]=data
    return args


def wants_detail(question):
    text=re.sub(r"\s+","",question)
    return bool(re.search(r"明细|详情|清单|名单|列出|逐条|哪些买家|details?\b|breakdown",text,re.I)
                and not re.search(r"(?:不(?:需要|用|要|含|附)|无需|省略|去掉|别)(?:看|列出|给|显示|导出)?(?:买家|客户)?(?:明细|详情|清单|名单)|只要汇总",text))


def export_formats(question):
    """Read the target of an explicit export, not an input filename or a Markdown reply."""
    text=question.casefold()
    if re.search(r"怎么|如何|只要代码|示例代码|不用执行|无需执行|不(?:要|必|用|需要)导出|无需导出",text):return set()
    names={"markdown":"md","excel":"xlsx","工作簿":"xlsx","图片":"png","图像":"png"}
    targets=set()
    for match in re.finditer(r"(?:导出|另存为|保存为|下载为|export\b|save as\b)([^。；;！?!？\n]{0,65})",text):
        segment=re.split(r"但|不用|不要|不(?:需要|必)|无需|而非|不含|只要正文|除外|without",match[1])[0]
        for key in re.findall(r"(?<![a-z])(?:excel|xlsx|csv|tsv|json|xml|markdown|md|txt|html|png|css|sql|js|ts|py|log|diff)(?![a-z])|工作簿|图片|图像",segment):
            targets.add(names.get(key,key))
    return targets


def wants_file(question):
    formats=export_formats(question)
    if formats:return "xlsx" in formats
    text=re.sub(r"\s+","",question)
    text=re.sub(r"导出(?:为)?(?:当前|这个|该)?(?:项目|源码|代码|压缩包|zip)","",text,flags=re.I)
    return bool(re.search(r"excel|xlsx|工作簿|导出",text,re.I)
                and not re.search(r"不(?:用|要|需要|必)?(?:做|生成|制作)?(?:excel|导出|表格|文件)|无需导出|只要文字",text,re.I))


def detail_sheet(tables,index,question,explicit):
    """Reject a summary-only delivery and prefer the requested details on opening."""
    if not wants_detail(question):return index
    summaries=[bool(re.search("总计|汇总|合计|概览|概要|summary|totals",t["title"],re.I))
               and len(t["rows"])<=1 for t in tables]
    need(not all(summaries),"目前只有汇总。请按原要求保留逐项明细和表头，没有匹配行时明确注明。",422,"BATCH_INPUT")
    if not explicit and summaries[index]:
        return next(i for i,summary in enumerate(summaries) if not summary)
    return index


def outstanding(turn,records):
    """Only enforce obligations with observable evidence. Never reissue a write."""
    batch=turn.batch
    if batch and batch.planned:return "请通过 inputs 获取授权范围内的底表，自行编写脚本处理用户所需结果。"
    if batch and batch.audit and batch.compute and not batch.calculated:
        return "已备好 inputs 中的底表，请自主编写脚本，用 emit_table 或 emit_workbook 返回可核对的结果再答复。"
    if not records:return ""
    last=records[-1]
    if (last.get("repairable") and not last["result"].get("success") and "code" in last["args"]
            and last["tool"] in ("batch_shop_data","run_python") and not (batch and batch.exported)):
        return "上次计算未通过。根据错误修正脚本，复用已取数据。"
    if ("create_workbook" in turn.allowed and not any(s.get("file_kind")=="xlsx" for s in turn.evidence.sources)
            and (batch and batch.audit and batch.audit.request.export or
                 wants_file(turn.text) and not ("file/png" in turn.task.required and not re.search("excel|xlsx|工作簿",turn.text,re.I)) and any(r["tool"] in ("run_python","batch_shop_data","execute_script","project_command") and
                    r["result"].get("success") and (r["result"]["data"].get("script") or r["tool"] in ("run_python","execute_script")
                    or r["tool"]=="project_command" and r["result"]["data"].get("tables")) for r in records))):
        return "用户要求的 Excel 尚未生成。沿用本轮结果生成文件，不重复查询或重算。"
    return ""


def unfinished(turn,records):
    batch=turn.batch
    if batch and batch.audit:
        text=batch.audit.answer()
        if batch.compute and not batch.calculated:
            text+="\n\n本次脚本未通过核对，保留已取回的询盘底表。"
    else:
        text="本次批量任务未全部完成。"
    if records and not records[-1]["result"].get("success"):
        text+="\n\n"+records[-1]["result"]["error"]
    if wants_file(turn.text) and not any(x.get("file_kind")=="xlsx" for x in turn.evidence.sources):
        text+="\n\nExcel 未生成。"
    return text


def compact_preview(tab):
    """Keep identifiers intact. Full multi-line lists remain in the saved table."""
    from .agent_result import _data_table
    rows=tab["rows"][:6]
    columns=tab["columns"]
    def priority(i):
        label=columns[i]
        if label in ("旺旺账号","买家账号","买家ID","客户账号"):return 0
        if label in ("店铺","涉及店铺","询盘店铺","询盘店数","首次","末次","首次询盘日","末次询盘日"):return 1
        return 2
    concise=[i for i in range(len(columns)) if priority(i)==0 or
             all(len(str(row[i] or ""))<=40 for row in rows)]
    chosen=sorted(concise,key=priority)[:5]
    if not chosen:chosen=[0]
    return _data_table(dict(title=tab["title"],total=len(tab["rows"]),
        columns=[columns[i] for i in chosen],formats=[tab["formats"][i] for i in chosen],
        rows=[[r[i] for i in chosen] for r in rows]))


def delivery(turn,answer):
    """Attach actual projected rows if prose omitted a requested detail preview."""
    from .agent_evidence import escape
    batch=turn.batch
    if not batch or not batch.tables or not 0<=batch.focus<len(batch.tables):return ""
    if not (batch.calculated or batch.exported or batch.audit):return ""
    if batch.audit and batch.compute and not batch.calculated:return ""
    tab=batch.tables[batch.focus]
    rows=tab["rows"]
    lines=[]
    if batch.warnings and not any(word in answer for word in ("不全","缺失","已核样本","不完整","缺口","incomplete","partial")):
        lines.append(f"> {len(batch.warnings)} 个查询范围来源不全，结果仅代表已核样本。")
    if batch.audit and batch.audit.total and "率" in turn.text:
        a=batch.audit
        rate=f"{a.repeated/a.total:.2%}"
        if rate not in answer:
            label="已核样本" if a.gaps else "全期"
            lines.append(f"{label}跨店重复率为 **{rate}**（{a.repeated} ÷ {a.total}）。")
    if wants_detail(turn.text) and not re.search("仅导出|仅下载|只(?:给|发|要)(?:文件|表格|excel)|正文不(?:用|要)|不要展示",turn.text,re.I):
        if rows:
            col=next((i for i,k in enumerate(tab["columns"]) if "旺旺" in k),0)
            shown=sum(1 for r in rows[:3] if r[col] is not None and str(r[col]) in answer)
            if shown<min(3,len(rows)) or not re.search(r"\|\s*:?-{2,}",answer):
                lines.append(compact_preview(tab))
        elif batch.audit and not batch.audit.repeated:
            lines.append("已核样本中没有跨店买家。")
        if batch.exported and len(batch.tables)>1:
            lines.append(f"Excel 共 {len(batch.tables)} 张表，打开即看「{escape(tab['title'])}」{len(rows)} 行。")
    return "".join("\n\n"+line for line in lines)
