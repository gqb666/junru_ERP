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
MAX_SHELL_PROBES=4
# A real script or build may legitimately take several Shell calls.  When
# none of those calls produces a declared artifact, however, continuing to
# invent another script is a no-progress loop.  Keep this bound separate from
# the smaller read-only probe budget so pip/npm/build commands remain open.
MAX_SHELL_NO_PROGRESS=12

# Commands which only inspect the shared VM.  A no-output command that can
# mutate the workspace (pip/npm install, git clone, arbitrary Python, etc.) is
# still allowed to run as part of a real task and must not consume this budget.
_SHELL_PROBE=re.compile(
    r"^(?:pwd|ls(?:\s|$)|find(?:\s|$)|which(?:\s|$)|where(?:\s|$)|"
    r"command\s+-v(?:\s|$)|type(?:\s|$)|uname(?:\s|$)|whoami(?:\s|$)|"
    r"id(?:\s|$)|env(?:\s|$)|printenv(?:\s|$)|"
    r"git\s+(?:status|branch|log|diff)(?:\s|$)|"
    r"(?:python|python3|node|npm|pip|pip3)\s+--version(?:\s|$))",
    re.I,
)


def _is_shell_probe(command):
    command=str(command or "").strip()
    # A compound command can hide a write after a harmless-looking prefix.
    # Let the model run it when needed instead of spending the probe budget.
    return bool(command and not re.search(r"[;&|<>]", command)
                and _SHELL_PROBE.match(command))

_USER_INPUT_ERRORS={"AMBIGUOUS","GUIDE_LOOKUP","ATTACHMENT_INDEX","CONFLICT",
                    "FORBIDDEN","STALE_VERSION","SHOP_AUTH_REQUIRED",
                    "CONNECTOR_LOGIN_REQUIRED","CONNECTOR_STALE"}


def repair_attempts(name, records):
    """Return the number of failed attempts for one tool in this turn."""
    return sum(1 for row in records
               if row.get("tool")==name and not row.get("result",{}).get("success"))


def shell_probe_limit(records, args):
    """Stop endless exploratory or no-progress Shell calls.

    Read-only environment probes have a small budget.  Productive commands
    retain a larger budget, but a dozen successful calls without a declared
    output is also treated as a loop and handed back to the model for a final
    response.
    """
    args = args or {}
    if args.get("outputs"):
        return False
    command = str(args.get("command", "")).strip()
    # Older records and unit callers may omit the command.  Keep their
    # conservative behaviour, while real calls classify the command itself.
    probes = 0
    no_progress = 0
    for row in records:
        if row.get("tool") != "project_shell" or not row.get("result", {}).get("success"):
            continue
        data = row.get("result", {}).get("data") or {}
        if data.get("files"):
            continue
        no_progress += 1
        previous = str(row.get("args", {}).get("command", "")).strip()
        if previous and not _is_shell_probe(previous):
            continue
        probes += 1
    return probes >= MAX_SHELL_PROBES or no_progress >= MAX_SHELL_NO_PROGRESS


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
    # Installing a package that has no executable is a failed preparation step.
    # It produces no side effect and must leave the ReAct loop free to choose a
    # native office tool or another valid implementation. Treating this as a
    # scope failure made a resumed task fall into the generic INVALID_ARGUMENT
    # fallback instead of repairing the request.
    if job.name == "install_cli" and code == "CLI_FAILED":
        return False
    if code == "REPEAT_LIMIT":
        return False
    if job.name in {"create_presentation", "create_document"} and code in {
            "TASK_INPUT", "OUTPUT_INVALID", "JOB_FAILED", "INVALID_ARGUMENT"}:
        return False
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


def reopen_after_safe_failure(turn, records):
    """Reopen a legacy paused scope after a known, side-effect-free failure.

    Older checkpoints may already contain the pre-fix blocked flag. Only clear
    it when every failed record is the CLI-discovery failure handled above and
    no uncertain external effect was recorded. Authority and external-write
    failures remain blocked.
    """
    if not turn.scope_state.blocked or turn.unknown_effect:
        return False
    failed = [r for r in records if not r.get("result", {}).get("success")]
    if not failed:
        return False
    for row in failed:
        result = row.get("result", {})
        if row.get("tool") != "install_cli" or result.get("error_code") != "CLI_FAILED":
            return False
    turn.scope_state.blocked = False
    return True


def retry_read(name, code):
    # Search has already tried all available providers. Give the model a
    # chance to use an actual link instead of repeating the same outage.
    if name == "web_search" and code == "WEB_UNAVAILABLE":
        return False
    return code in TRANSIENT and readonly(name)


# Keep the original tool/interface exception for the model. A rewritten
# generic message hides the upstream cause and prevents the model from fixing
# its call. Credentials are removed at the skill/connector boundary, not here.
def safe_failure(name,err):
    if name in SHOP and err.code=="INVALID_ARGUMENT" and "排序" in err.message and "sort" not in err.message:
        raw=err.raw if err.raw is not None else {"message":err.message,"code":err.code,"status":err.status}
        return Rule(err.message+" 请按工具定义修改 sort。",err.status,err.code,raw=raw)
    return err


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
    if job.name in {"create_presentation", "create_document"} and code in {
            "TASK_INPUT", "OUTPUT_INVALID", "JOB_FAILED", "INVALID_ARGUMENT"}:
        return repair_attempts(job.name,records)<MAX_REPAIR_ATTEMPTS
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
