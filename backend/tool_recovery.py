"""Bounded recovery for an already selected, authorized read-only tool."""
from datetime import date,timedelta
import re
from agent.extended_schemas import SHOP,REPORTS,WRITES
from agent.merchant import AD_TOOLS
from agent.toolkit import TOOLS
from .core import Rule


TRANSIENT={
    "CONNECTOR_BUSY":"店铺连接暂时繁忙。",
    "CONNECTOR_UNREACHABLE":"店铺连接中断。",
    "CONNECTOR_TIMEOUT":"读取店铺数据超时。",
    "CONNECTOR_RATE_LIMITED":"店铺服务暂时限流。",
    "UNAVAILABLE":"查询服务暂时不可用。",
    "WEB_UNAVAILABLE":"公开网页暂时无法访问。",
}

# A failed preflight call is safe to send back through the model.  Keep the
# bound small so a malformed plan cannot consume the whole turn or loop forever.
# This is a count of failed tool calls, including the first attempt.
MAX_REPAIR_ATTEMPTS=3

_USER_INPUT_ERRORS={"AMBIGUOUS","GUIDE_LOOKUP","ATTACHMENT_INDEX","CONFLICT",
                    "FORBIDDEN","STALE_VERSION","SHOP_AUTH_REQUIRED",
                    "CONNECTOR_LOGIN_REQUIRED","CONNECTOR_STALE"}


def repair_attempts(name, records):
    """Return the number of failed attempts for one tool in this turn."""
    return sum(1 for row in records
               if row.get("tool")==name and not row.get("result",{}).get("success"))


def auto_repairable(record):
    """A reminder can invite another approach. Never replay an effect here."""
    from .call_edits import EDITABLE

    result = record.get("result", {})
    return (record.get("tool") in EDITABLE and record.get("repairable")
            and not result.get("success") and result.get("error_code") not in _USER_INPUT_ERRORS
            and not (record.get("step") or {}).get("recovered"))


def retry_candidate(records, prompted):
    for row in reversed(records):
        if not auto_repairable(row) or row["id"] in prompted:
            continue
        if repair_attempts(row["tool"], records) < MAX_REPAIR_ATTEMPTS:
            return row
    return None


def stops_scope(turn, job, code):
    """Only a scope/authority failure or an uncertain effect closes the tool path."""
    if turn.scope_state.blocked or code in {"FORBIDDEN", "AMBIGUOUS", "STALE_VERSION",
                                            "CONFLICT", "SHOP_AUTH_REQUIRED", "CONNECTOR_STALE",
                                            "CONNECTOR_LOGIN_REQUIRED"}:
        return True
    if job.name in turn.external:
        return not turn.external[job.name]["spec"].get("readonly", False)
    if code == "SOURCE_SCOPE" or code in TRANSIENT or job.name in {"web_fetch", "web_search"}:
        return False
    if job.name in {"create_workbook", "extend_workbook", "draw_chart", "run_python", "execute_script",
                   "load_skill", "search_skills", "inspect_tables", "batch_read_tools", "run_skill_script"}:
        return False
    # Preserve the existing protections on unresolved ledger objects, store
    # bindings and unfamiliar write outcomes. These are not network failures.
    return not job.repair


def retry_read(name, code):
    # Search has already tried all available providers. Give the model a
    # chance to use an actual link instead of repeating the same outage.
    if name == "web_search" and code == "WEB_UNAVAILABLE":
        return False
    return code in TRANSIENT and readonly(name)


# Preserve the internal error class in chat. Do not forward raw exceptions,
# merchant payloads, provider messages or the generic draft-amount hint.
def safe_failure(name,err):
    if name == "web_search" and err.code == "WEB_UNAVAILABLE":
        return Rule("搜索来源暂时不可用，可用网页读取核实已知的公开链接。", 503, err.code)
    if name == "web_fetch" and err.code in {"WEB_ADDRESS", "WEB_SSRF", "WEB_NO_CONTENT",
                                            "WEB_TOO_LARGE", "WEB_REDIRECT"}:
        return err
    if name=="run_python" and err.code=="JOB_FAILED":return err
    if name=="create_workbook" and err.code=="WORKBOOK_LAYOUT":return err
    if name=="draw_chart" and err.code=="CHART_DATA":return err
    if name=="load_skill" and err.code=="GUIDE_LOOKUP" and err.status==422:return err
    if err.status in (401,403):
        return Rule("账号或查询权限已变化，请刷新后重试。",err.status,"FORBIDDEN")
    if err.code in TRANSIENT:
        return Rule(TRANSIENT[err.code],503,err.code)
    if err.code in ("SHOP_AUTH_REQUIRED","CONNECTOR_LOGIN_REQUIRED","CONNECTOR_STALE","STALE_VERSION","CONFLICT"):
        return Rule("授权、配置或记录状态已变化，请核对后再试。",409,err.code)
    if err.code=="SHOP_FAILED":
        return Rule("店铺未返回可核对的数据，请检查查询条件。",409,err.code)
    if err.code=="INVALID_ARGUMENT" and name in SHOP:
        if "起止日期" in err.message or "连续日期" in err.message:
            return Rule("请同时提供有效起止日期，结束日不得早于开始日。")
        if "排序" in err.message:return Rule("该查询不支持这个排序字段，请按工具定义修改 sort。")
        return Rule("请检查本次店铺查询的字段、日期和筛选条件。")
    if err.code in ("BAD_RESPONSE","CONNECTOR_BAD_RESPONSE"):
        return Rule("查询服务返回的数据格式不完整。",502,err.code)
    if err.code=="NOT_FOUND":
        return Rule("当前授权范围内未找到该记录。",404,err.code)
    return Rule("本次操作未完成，请核对查询条件或服务状态。",422,err.code)


def readonly(name):
    from .shop_registry import LABELS
    if name in LABELS:return True
    return name not in WRITES and (name in SHOP or name in REPORTS or name in {
        "find_subjects","search_customers","list_orders","sales_summary","list_deals","list_inquiries",
        "list_payments","cash_summary","get_payment","get_order","receivables","customer_followups",
        "inquiry_summary","deal_queue","read_file","load_skill","search_skills"
    } or name in {"web_search","web_fetch"})


def repairable(job,records):
    exc=job.error
    code=exc.code if isinstance(exc,Rule) else str(exc)
    if job.name in {"create_workbook","extend_workbook","draw_chart"} and code in {"WORKBOOK_LAYOUT","CHART_DATA","REPAIR_REQUIRED","OUTPUT_INVALID","INVALID_ARGUMENT"}:
        # These tools validate everything before saving.  A failed preflight
        # has no side effect, so the ReAct loop may ask the model to repair it.
        return repair_attempts(job.name,records)<MAX_REPAIR_ATTEMPTS
    if not readonly(job.name):return False
    if job.name=="load_skill" and code in ("GUIDE_LOOKUP","INVALID_ARGUMENT"):return True
    if code in ("CALENDAR_MISMATCH","ALIAS_MISMATCH","BASIS_MISMATCH","ATTACHMENT_INDEX"):
        return not any(r["result"].get("error")==exc.message for r in records)
    if code not in ("INVALID_ARGUMENT","SHOP_FAILED") or job.name not in SHOP:return False
    # Never offer retries for unknown control fields or a changed access scope.
    fields=TOOLS[job.name]["inputSchema"]["properties"]
    if set(job.raw)-set(fields)-{"buyer_index","buyer_id","view","solution_id"}:return False
    return not any(r["tool"]==job.name and r.get("repairable") and r["args"]==job.raw for r in records)


def corrected_steps(job, records):
    """Resolve all earlier attempts for the same target without masking unrelated failures."""
    if job.previous_step:
        yield job.previous_step
    for record in records:
        step = record.get("step")
        if (not step or step.get("recovered") or record["tool"] != job.name
                or record["result"].get("success") or not record.get("repairable")):
            continue
        old = record.get("resolved") or record["args"]
        keys = ("store", "stores", "date", "start", "end", "plan", "solution", "solution_id",
                "buyer_id", "item", "keyword", "category", "label", "dimension", "offset", "version")
        if old.get("title") and job.args.get("title") and old["title"] != job.args["title"]:
            continue
        if all(old.get(k) == job.args.get(k) for k in keys):
            yield step


def split_ranges(pending,limit,history=()):
    """Partition before execution. Each segment has its own quota slot and trace."""
    calls=[]
    for item in pending:
        args=item["arguments"]
        if item["name"] not in AD_TOOLS or "start" not in TOOLS[item["name"]]["inputSchema"]["properties"]:
            calls.append(item)
            continue
        if "start" not in args and "end" not in args and args.get("scope","continue")=="continue":
            prior=next((a for n,a in reversed(history) if n in SHOP and n!="list_1688_stores"),{})
            if prior.get("start") and prior.get("end"):
                args=args|dict(start=prior["start"],end=prior["end"])
        try:
            a,b=(args[k] for k in ("start","end"))
            if not all(isinstance(v,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",v) for v in (a,b)):
                raise ValueError
            start,end=date.fromisoformat(a),date.fromisoformat(b)
        except (KeyError,ValueError):
            calls.append(item)
            continue
        count=(end-start).days+1
        if count<=31:
            calls.append(item)
            continue
        total=(count+30)//31
        for i in range(min(total,limit+1)):
            first=start+timedelta(days=i*31)
            last=first+timedelta(days=min(30,(end-first).days))
            part=dict(args,start=first.isoformat(),end=last.isoformat())
            calls.append(item|dict(arguments=part,segment=f"第 {i+1}/{total} 段",span=(a,b)))
    return calls
