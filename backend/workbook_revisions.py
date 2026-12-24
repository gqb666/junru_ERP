"""Append columns to an authorized chat workbook without reconstructing earlier cells."""
from copy import copy
from io import BytesIO
import math

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter, range_boundaries

from . import ai_access, artifacts, db, excel, table_details
from .core import need

NAME = "extend_workbook"
LABEL = "补列并另存工作簿"
FORMATS = {"auto": "General", "text": "@", "integer": "#,##0",
           "money": "#,##0.00", "percent": "0.00%"}


def definition(turn, tool):
    column = {
        "type": "object",
        "properties": {
            "sheet": {"type": "integer", "minimum": 1, "description": "工作表序号，默认第一张"},
            "header_row": {"type": "integer", "minimum": 1,
                           "description": "表头的实际行号。普通导出默认 3，自定义表格默认 1。"},
            "header": {"type": "string", "minLength": 1, "maxLength": 100},
            "values": {"type": "array", "minItems": 1,
                       "items": {"type": ["number", "boolean", "string", "null"], "maxLength": 32767},
                       "description": "从表头下一行开始按原顺序填写，空缺用 null，编号传字符串。"},
            "format": {"type": "string", "enum": list(FORMATS)},
        },
        "required": ["header", "values"],
        "additionalProperties": False,
    }
    return tool(
        NAME, "在本会话已生成的工作簿右侧补列，保留原单元格、合并、公式和格式，另存为新版。"
              "先用 read_saved_table 核对版本和行序。仅填写新列，文本不会作为公式执行。",
        {"version": table_details.version_field(len(turn.book_versions)),
         "title": {"type": "string", "minLength": 1, "maxLength": 95},
         "columns": {"type": "array", "minItems": 1, "items": column}},
        ["columns"],
    )


def formula_cache(book, original):
    # openpyxl preserves formulas but drops their cached values on save.
    # None denotes an intentional blank, e.g. a ratio without a denominator.
    values = load_workbook(BytesIO(original), read_only=True, data_only=True, keep_links=False)
    try:
        caches = []
        for sheet, data in zip(book, values):
            cache = {}
            for row, cached in zip(sheet.iter_rows(), data.iter_rows(values_only=True)):
                for cell, value in zip(row, cached):
                    if cell.data_type == "f" and value is not None:
                        need(type(value) in (int, float) and math.isfinite(value),
                             f"{sheet.title}!{cell.coordinate} 的公式结果无法无损保留。", 422, "TASK_INPUT")
                        cache[cell.coordinate] = value
            caches.append(cache)
        return caches
    finally:
        values.close()


def add_column(sheet, spec):
    header = spec["header"].strip()
    values = spec["values"]
    first = spec.get("header_row")
    if first is None:
        first = 3 if table_details.standard_header(sheet) else 1
    need(header and 1 <= first < sheet.max_row and first + len(values) <= sheet.max_row,
         f"「{sheet.title}」共 {sheet.max_row} 行，表头在第 {first} 行。请核对新列标题与数据长度。",
         422, "TASK_INPUT")
    last_column = sheet.max_column
    need(last_column < 16384, "工作表没有可用的空列。", 422, "TASK_INPUT")
    target = last_column + 1
    fmt = spec.get("format", "auto")
    for n, value in enumerate([header, *values], first):
        if n > first and value is not None and fmt in ("money", "percent", "integer"):
            need(type(value) in (int, float) and math.isfinite(value),
                 f"「{sheet.title}」第 {n} 行「{header}」请提供数字或 null。", 422, "TASK_INPUT")
        cell = sheet.cell(n, target)
        peer = sheet.cell(n, last_column)
        cell.font, cell.fill = copy(peer.font), copy(peer.fill)
        cell.border, cell.alignment = copy(peer.border), copy(peer.alignment)
        if n > first:
            cell.number_format = FORMATS[fmt]
        excel.put(cell, value)
    letter = get_column_letter(target)
    width = max(excel.width(v) for v in [header, *values])
    sheet.column_dimensions[letter].width = min(60, max(12, width + 3))
    if sheet.auto_filter.ref:
        left, row, right, end = range_boundaries(sheet.auto_filter.ref)
        if right == last_column and first == row:
            sheet.auto_filter.ref = f"{get_column_letter(left)}{row}:{letter}{end}"
    return f"{sheet.title}!{letter}{first}:{letter}{first + len(values)}"


def extend(turn, args):
    version = args.get("version", 1)
    with db.Session() as session:
        user = turn.verify(session)
        source = table_details.authorized_book(session, user, turn, version)
        meta, raw = artifacts.read(user, source["file_id"])
        need(meta.get("source") in ("created", "workbook", "chart", "program")
             and meta["kind"] == "xlsx" and meta.get("folder", "") == turn.directory_id,
             table_details.MISSING, 404)
    book = load_workbook(BytesIO(raw), keep_links=False)
    try:
        caches = formula_cache(book, raw)
        sheets = [sheet for sheet in book if sheet.sheet_state == "visible"]
        changes = []
        for col in args["columns"]:
            index = col.get("sheet", 1)
            need(index <= len(sheets), f"该版本有 {len(sheets)} 张工作表，请核对 sheet。", 422, "TASK_INPUT")
            changes.append(add_column(sheets[index - 1], col))
        revised = excel.checked_template(book, caches)
    finally:
        book.close()
    title = args.get("title") or (meta["name"][:-5][:90] + " · 补列")
    with db.Session() as session:
        user = turn.verify(session)
        table_details.authorized_book(session, user, turn, version)
        need("create_workbook" in turn.allowed and ai_access.permitted(user, "create_workbook"),
             "文件生成权限已变化。", 403, "FORBIDDEN")
        item = artifacts.save(user, title.removesuffix(".xlsx") + ".xlsx", revised,
                              meta["source"], chart=meta.get("chart"))
    turn.evidence.sources.append(dict(title=item["name"], file_id=item["id"], file_kind="xlsx",
                                      tool=NAME, month=turn.month))
    return dict(summary=f"已补 {len(changes)} 列并另存为新版", version=version, ranges=changes,
                name=item["name"], size=item["size"])
