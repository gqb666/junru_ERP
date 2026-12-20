"""Static review of active worksheets plus the installed workbook lint CLI.

Formula cells are never evaluated. Ignore inactive tab contents but report live references to those tabs.
"""
from io import BytesIO
from zipfile import ZipFile
import base64
import json
import re

STOPPED=re.compile(r"停[\])）】\s]*$")
MAX_ROWS=800
TIPS={
    "WB001":"建议采用兼容中文的默认字体","WS001":"表格较宽，建议冻结表头","WS002":"表头缺少醒目标识",
    "FMT001":"核对数字格式","NUM001":"百分比可能放大了 100 倍","HL001":"链接格式无效",
    "CH001":"图表缺少数据系列","CH002":"图表系列过多，建议拆开","CH003":"系列引用仅指向单个单元格",
    "CH004":"图表缺少分类轴","CH005":"图表数据指向不存在或已停用的工作表","CH010":"网格线过重",
    "CH011":"坐标轴标题可能与图例重叠","CH012":"纵轴应标明数字单位","CH013":"图表采用了兼容性较差的样式",
    "CH014":"同页图表尺寸差异较大","CH015":"分类轴可能无法正常显示","CH016":"纵轴未设置主刻度",
    "CH017":"纵轴范围可能掩盖趋势","CH018":"图例可能遮挡绘图区","CH019":"图表坐标轴关联失效",
    "CH020":"折线数据点不足","CH021":"图表数据源可能被隐藏","CH022":"坐标轴显示设置不完整",
    "CH023":"图表之间发生重叠","CH024":"图表遮挡了表格内容",
}
def safe_size(raw):
    if len(raw)>5*1024*1024:raise ValueError()
    with ZipFile(BytesIO(raw)) as z:
        if len(z.infolist())>600 or sum(i.file_size for i in z.infolist())>32*1024*1024:raise ValueError()
        count=0
        for name in z.namelist():
            lower=name.lower()
            if lower.endswith((".bin",".exe")) or "externallinks/" in lower:raise ValueError()
            if lower.startswith("xl/worksheets/") and lower.endswith(".xml"):
                xml=z.read(name)
                count+=len(re.findall(br"<(?:\w+:)?c(?:\s|/|>)",xml))
                if count>200000:raise ValueError()

def formula_issues(value,active,off):
    from openpyxl.formula import Tokenizer
    if not isinstance(value,str):return
    try:parts=Tokenizer(value).items
    except Exception:
        yield "F_PARSE","公式使用了无法识别的语法，需人工核对"
        return
    for part in parts:
        if part.type!="OPERAND":continue
        if part.subtype=="ERROR" or part.subtype=="RANGE" and "#REF!" in part.value.upper():
            yield "F_REF","公式包含失效引用或错误值"
        elif part.subtype=="RANGE" and "!" in part.value:
            ref=part.value.rsplit("!",1)[0].strip("'").replace("''","'")
            for sheet in ref.split(":"):
                if "[" in sheet or "]" in sheet:
                    yield "F_EXT","公式引用外部工作簿，需核对来源"
                elif sheet.casefold() in off:
                    yield "F_OFF","公式引用了"+off[sheet.casefold()]+"工作表「"+sheet+"」"
                elif sheet.casefold() not in active:
                    yield "F_MISSING","找不到被引用的工作表「"+sheet+"」"

def inspect(raw,cwd,command):
    from openpyxl import load_workbook
    safe_size(raw)
    book=load_workbook(BytesIO(raw),keep_links=False)
    errors=warnings=infos=formulas=0
    issues=[]
    def add(level,location,code,why,formula=""):
        nonlocal errors,warnings,infos
        errors+=int(level=="error")
        warnings+=int(level=="warning")
        infos+=int(level=="info")
        if len(issues)<MAX_ROWS:
            issues.append([level,str(location)[:120],code[:32],why[:160],str(formula)[:300]])
    off={s.title.casefold():("已停用" if STOPPED.search(s.title) else "隐藏") for s in book.worksheets
            if s.sheet_state!="visible" or STOPPED.search(s.title)}
    active={s.title.casefold() for s in book.worksheets}-set(off)
    if not active:raise ValueError()
    for tab in list(book.worksheets):
        if tab.title.casefold() not in active:
            book.remove(tab)
            continue
        # Iterate materialized cells. Sparse, styled sheets can have huge dimensions.
        if tab.max_row>200000 or tab.max_column>2000 or tab.max_row*tab.max_column>1200000:raise ValueError()
        for cell in tab._cells.values():
            if cell.data_type not in ("e","f"):continue
            where=tab.title+"!"+cell.coordinate
            if cell.data_type=="e":
                add("error",where,"F_VALUE","单元格保存了错误值",cell.value)
                continue
            formulas+=1
            formula=getattr(cell.value,"text",cell.value)
            for code,msg in dict.fromkeys(formula_issues(formula,active,off)):
                add("error" if code in ("F_REF","F_MISSING") else "warning",where,code,msg,formula)
    dest=cwd/"active.xlsx"
    if off:book.save(dest)
    else:dest.write_bytes(raw)
    book.close()
    del book
    result=json.loads(command("workbook",cwd,"active.xlsx"))
    if result["status"] not in ("issues_found","success"):raise ValueError()
    original=result["summary"]
    errors+=int(original["errors"]);warnings+=int(original["warnings"]);infos+=int(original["infos"])
    for item in result["issues"]:
        level=item.get("severity","info")
        code=item["code"]
        if len(issues)<MAX_ROWS:
            issues.append([level,str(item.get("location","工作簿"))[:120],code[:32],TIPS.get(code,"请核对图表或单元格格式"),""])
    return dict(review=dict(sheets=len(active),skipped=len(off),formulas=formulas,errors=errors,warnings=warnings,infos=infos,
                            issues=issues,truncated=len(issues)<errors+warnings+infos))

def review(job,cwd,command):
    return inspect(base64.b64decode(job["xlsx"],validate=True),cwd,command)