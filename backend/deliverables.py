"""Server-side commitments survive replanning. Never infer multiple deliveries from one receipt."""
from datetime import date
from io import BytesIO
import re
from agent.extended_schemas import NATIVE
from . import artifacts, db
from .core import Rule

from .office_tools import FORMATS as OFFICE_FORMATS

OUTPUT_TOOLS = {**OFFICE_FORMATS, **dict.fromkeys(NATIVE, "xlsx"), "write_file": "file",
                "create_workbook": "xlsx", "extend_workbook": "xlsx", "draw_chart": "xlsx", "project_export": "zip"}

DIRECTORY={"search_capabilities","batch_read_tools","list_1688_stores","search_skills","load_skill","search_1688_tools","inspect_tables","task_plan",
           "search_accio_tools","describe_accio_tool","remember_preference","prepare_business_draft"}


def targets(turn):
    """Compatibility hook kept for old callers.

    Delivery commitments now come from model-authored `task_plan` items or
    concrete tool receipts.  This function deliberately does not inspect the
    question and never writes inferred requirements into the turn.
    """
    return None


def files(turn):
    seen=set()
    for s in turn.evidence.sources:
        key=s.get("file_id")
        if not key or key in seen or (s.get("tool")=="project_export" and s.get("revision")!=turn.project_version):continue
        seen.add(key)
        yield key,s


def inspect_file(meta, body, expected):
    """Read the actual output, not the model's description of it."""
    from zipfile import ZipFile
    from openpyxl import load_workbook
    from cloud.workbook_review import formula_issues

    kind = meta["kind"]
    if kind != expected or len(body) != meta["size"] or not body:
        raise ValueError("文件类型或长度不符")
    item = dict(kind=kind, name=meta["name"], sheets=[], headers={}, rows={})
    if kind == "xlsx":
        book = load_workbook(BytesIO(body), read_only=True, data_only=False, keep_links=False)
        try:
            if not book.worksheets:
                raise ValueError("没有工作表")
            item["sheets"] = book.sheetnames
            names = {v.casefold() for v in book.sheetnames}
            for sheet in book.worksheets:
                headings = {}
                populated = 0
                for row in sheet:
                    filled = False
                    for cell in row:
                        if cell.value is None:
                            continue
                        filled = True
                        if cell.data_type == "e":
                            raise OutputIssue(f"{sheet.title}!{cell.coordinate} 含错误值，请核对公式。")
                        if cell.data_type == "f":
                            formula = getattr(cell.value, "text", cell.value)
                            issues = formula_issues(formula, names, {})
                            if any(code in ("F_REF", "F_MISSING", "F_EXT") for code, _ in issues):
                                raise OutputIssue(f"{sheet.title}!{cell.coordinate} 的公式引用无效。")
                        if populated < 12:
                            # Use the exact first occurrence and its own sheet.
                            # A title and date above a header are not detail rows.
                            headings.setdefault(str(cell.value)[:100], populated+1)
                    populated += int(filled)
                if not populated:
                    raise OutputIssue(f"工作表「{sheet.title}」没有内容。")
                item["rows"][sheet.title] = populated
                item["headers"][sheet.title] = headings
        finally:
            book.close()
    elif kind in OFFICE_FORMATS.values():
        from .office_files import contents
        contents(body, kind, generated=True)
    elif kind == "zip":
        with ZipFile(BytesIO(body)) as archive:
            if not archive.namelist() or archive.testzip():
                raise OutputIssue("压缩包为空或文件损坏。")
    elif kind == "png" and not body.startswith(b"\x89PNG\r\n\x1a\n"):
        raise OutputIssue("图片格式无效。")
    elif kind == "pdf" and not body.startswith(b"%PDF-"):
        raise OutputIssue("PDF 格式无效。")
    return item


class OutputIssue(ValueError):
    """Only public artifact names and locations, never raw parser exceptions."""


def check_files(turn, pending=()):
    """Only verified, currently accessible artifacts can become download cards."""
    candidates = dict(files(turn))
    candidates.update(pending)
    candidates = {k: v for k, v in candidates.items() if k not in turn.task.verified}
    if not candidates:
        return []
    errors = []
    with db.Session() as session:
        user = turn.verify(session)
        for key, source in candidates.items():
            name = source.get("title", "")
            try:
                meta, body = artifacts.read(user, key)
                name = meta["name"]
                verified = inspect_file(meta, body, source["file_kind"])
                artifacts.publish(user, key)
                turn.task.verified[key] = verified
                continue
            except Rule as exc:
                if exc.status in (401, 403, 409):
                    raise
                reason = "保存的文件无法重新打开。"
            except OutputIssue as exc:
                reason = str(exc)
            except Exception:
                # Parsers may include the document body or local paths in their errors.
                reason = "文件回读失败，请重新生成并检查内容与格式。"
            turn.evidence.sources[:] = [s for s in turn.evidence.sources if s.get("file_id") != key]
            if (turn.generated_table or {}).get("file_id") == key:
                turn.generated_table = None
            identity = file_target(source["file_kind"], name)
            errors.append(dict(kind=source["file_kind"], target=identity,
                               reason=f"「{name}」{reason}" if name else reason))
    return errors


def file_target(kind, name):
    # Two deliverables may share a format. Finishing one cannot clear a
    # read-back failure for a different file in this turn.
    return f"{kind}/{name}" if name else kind


def verify_job(turn, job):
    """Check the current call before reporting success to either consumer."""
    pending = {}
    data = job.data or {}
    if job.name in OUTPUT_TOOLS and data.get("file_id"):
        pending[data["file_id"]] = {"file_kind": data["kind"], "title": data.get("name", "")}
    previous = set(turn.task.verified)
    errors = check_files(turn, pending)
    job.outputs = [k for k in turn.task.verified if k not in previous]
    if errors:
        job.error = Rule(" ".join(e["reason"] for e in errors[:4]), 422, "OUTPUT_INVALID")
        job.data = None
        for error in errors:
            turn.task.file_gaps[error["target"]] = error["reason"]


def observe(turn, job):
    """Track actual file operations independently of whether a plan was written."""
    kind = OUTPUT_TOOLS.get(job.name)
    if not job.error and job.name in ("project_shell", "project_command"):
        # A shell process can exit successfully while an explicitly requested
        # output was never returned by the VM. Keep that gap in the task
        # contract so another artifact cannot make the answer claim that the
        # requested Word/PPT/PDF was delivered.
        for name in (job.data or {}).get("missing_outputs", ()):
            suffix = name.rsplit(".", 1)[-1].lower() if "." in name else "file"
            turn.task.file_gaps.setdefault(file_target(suffix, name), f"「{name}」文件未生成")
    if job.name == "batch_shop_data" and job.raw.get("export"):
        kind = "xlsx"
    if job.error and kind and getattr(job.error, "code", "") != "OUTPUT_INVALID":
        turn.task.file_gaps.setdefault(kind, f"{kind.upper()} 文件未生成")
    if not job.error:
        for key in job.outputs:
            item = turn.task.verified[key]
            turn.task.file_gaps.pop(file_target(item["kind"], item["name"]), None)
            turn.task.file_gaps.pop(item["kind"], None)
            turn.task.file_gaps.pop("file", None)


def outcome(turn, records):
    """The SSE stream can end even when the work is not complete."""
    count = sum(key in turn.task.verified for key, _ in files(turn))
    if turn.unknown_effect:
        state = "unknown"
    elif turn.task.incomplete or turn.partial:
        state = "partial" if count else "incomplete"
    elif count:
        state = "delivered"
    elif any(r["result"].get("success") and r["tool"] not in DIRECTORY for r in records):
        state = "completed"
    else:
        state = "answered"
    return {"status": state, "files": count}


def coverage(turn,rec):
    data=rec["result"].get("data",{})
    names=getattr(turn,"shop_names",())
    source=data.get("store","")
    scopes=set()
    if not rec["tool"].startswith("shop_1688_") and rec["tool"] not in ("batch_shop_data","read_1688_tool"):return scopes
    if "rows" in data and "店铺" in data.get("columns",[]):
        col=data["columns"].index("店铺")
        status=data["columns"].index("取数状态") if "取数状态" in data["columns"] else None
        for row in data["rows"]:
            if len(row)<=col or status is not None and (len(row)<=status or re.search("失败|不可用|未授权",str(row[status]))):continue
            scopes.update(n for n in names if row[col] in (n,n.removeprefix("1688")))
    else:
        if rec["tool"].startswith("shop_1688_") or rec["tool"]=="read_1688_tool":
            scopes.update(n for n in names if n==source or n.removeprefix("1688")==source)
    if rec["tool"]=="batch_shop_data":
        scopes.update(data.get("verified_stores",()))
    return scopes


def periods(record,store):
    data=record["result"].get("data",{})
    values=record.get("resolved") or {}
    if record["tool"]=="batch_shop_data":
        return [(r["start"],r["end"]) for r in data.get("verified_periods",()) if r["store"]==store]
    params=values.get("params",{})
    match=re.findall(r"\d{4}-\d{2}-\d{2}",str(data.get("date") or data.get("window") or ""))
    if match:return [(match[0],match[-1])]
    if values.get("start") and values.get("end"):return [(values["start"],values["end"])]
    day=values.get("date") or params.get("date")
    return [(day,day)] if day else []


def covers(ranges,start,end):
    cursor=start.toordinal()
    for a,b in sorted(ranges):
        try:left,right=date.fromisoformat(a).toordinal(),date.fromisoformat(b).toordinal()
        except (ValueError,TypeError):continue
        if left>cursor:break
        cursor=max(cursor,right+1)
    return cursor>end.toordinal()


def matches_sheet(doc, item):
    """A detail requirement cannot borrow headers or rows from a summary sheet."""
    sheets = item.get("sheets") or doc.get("sheets", ())
    columns = set(item.get("columns", ()))
    minimum = item.get("min_rows", 1 if columns else 0)
    if not sheets and not columns and not minimum:
        return True
    if doc["kind"] != "xlsx" or set(sheets) - set(doc["sheets"]):
        return False
    for sheet in sheets:
        positions = doc["headers"][sheet]
        if not columns.issubset(positions):
            continue
        header = max((positions[key] for key in columns), default=1)
        if doc["rows"][sheet] - header >= minimum:
            return True
    return False


def checklist(turn,records,proofs):
    items=[i.copy() for i in turn.task.items]
    for proof,title in turn.task.required.items():
        if any(i["proof"]==proof or proof=="file" and i["proof"].startswith("file/") for i in items):continue
        generic=next((i for i in items if i["proof"]=="file"),None)
        if proof.startswith("file/") and generic is not None:
            generic["proof"]=proof
        else:items.append(dict(title=title,proof=proof))
    actual=[]
    stores=set()
    for rec in records:
        result=rec["result"]
        data=result.get("data",{})
        name=rec["tool"]
        if not result.get("success") or data.get("status") in ("unavailable","failed","error"):continue
        scoped=coverage(turn,rec)
        stores.update(scoped)
        if name in OFFICE_FORMATS or name in DIRECTORY or name in ("draw_chart","create_workbook","extend_workbook","write_file","execute_script","run_python","project_command","project_shell","project_edit","project_export"):continue
        if name=="batch_shop_data" and not data.get("reads") and not data.get("reused"):continue
        for store in sorted(scoped) or [""]:
            actual.append((name,store,periods(rec,store),data.get("operation","")))
    if turn.batch:
        stores.update(d.get("store") for d in turn.batch.fetched.values())
        if turn.batch.audit:stores.update(turn.batch.audit.request.stores)
    requested=re.findall(r"(\d{4}-\d{2}-\d{2})\s*(?:到|至|–|—|~|～|-)\s*(\d{4}-\d{2}-\d{2})",turn.text)
    if len(requested)==1 and not (turn.batch and turn.batch.audit):
        try:start,end=map(date.fromisoformat,requested[0])
        except ValueError:pass
        else:
            for s in stores.copy():
                if not covers([r for _,store,dates,_ in actual if store==s for r in dates],start,end):stores.discard(s)
    docs=[(key, turn.task.verified[key]) for key, _ in files(turn) if key in turn.task.verified]
    claimed=set()
    used=set()
    out=[]
    # Match constrained requests before broad ones without changing display order.
    indexed=sorted(enumerate(items),key=lambda pair:-sum(bool(pair[1].get(k)) for k in
                   ("filename","sheets","columns","store","operation","date")))
    for position,item in indexed:
        proof=item["proof"]
        title=item["title"]
        ok=proof in proofs
        if proof.startswith("store/"):ok=proof[6:] in stores
        elif proof=="file" or proof.startswith("file/"):
            ext=proof.partition("/")[2]
            ok=False
            for key,doc in docs:
                if key in used or ext and doc["kind"]!=ext:continue
                if item.get("filename") and item["filename"]!=doc["name"]:continue
                if not matches_sheet(doc, item):
                    continue
                used.add(key)
                ok=True
                break
        elif proof=="query" or proof.startswith("tool/") and any(t[0]==proof[5:] for t in actual):
            required=item.get("store") or next((s for s in turn.shop_names if s.removeprefix("1688") in title),"")
            required_date=item.get("date") or ""
            op=item.get("operation") or ""
            ok=False
            for i,(tool,store,period,operation) in enumerate(actual):
                if i in claimed or proof.startswith("tool/") and proof[5:]!=tool:continue
                if required and required.removeprefix("1688")!=store.removeprefix("1688"):continue
                if required_date and not any(a<=required_date<=b for a,b in period) or op and op!=operation:continue
                if re.search("工商|征信|企业背调",title) and operation!="customer_88cha_company_query_data":continue
                claimed.add(i)
                ok=True
                break
        out.append((position,dict(title=title,proof=proof,done=ok)))
    return [row for _,row in sorted(out)]
