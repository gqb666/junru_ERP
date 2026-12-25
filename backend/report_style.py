"""Readable defaults for an unstyled table. Never rearrange cells or replace a template."""
from functools import lru_cache
import math
import re
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as letter

FONT = "微软雅黑"
INK, MUTED, ACCENT = "1A344B", "4F677B", "087568"
PAPER, PALE, BAND, TOTAL = "FFFFFF", "EDF5F7", "F4F8FB", "DDF2EB"
LINE = Side(style="thin", color="DDE7ED")
RULE = Side(style="thin", color=ACCENT)
BOTTOM = Border(bottom=LINE)
TOP = Border(top=RULE, bottom=RULE)
NUMBER = re.compile(r"(?:金额|费用|价格|单价|成本|消耗|花费|支出|收入|利润|余额|预算|销售额|回款额|[（(]元[)）])$")
PERCENT = re.compile(r"(?:率|占比|百分比|比例|[（(][%％][)）])$")
TOTAL_LABEL = re.compile(r"^(?:合计|小计|总计|汇总|总额|grand total|subtotal|total)(?:$|[ （(:：])", re.I)


@lru_cache(maxsize=32)
def font(size=10, color=INK, bold=False):
    return Font(name=FONT,size=size,color=color,bold=bold)


@lru_cache(maxsize=12)
def fill(color):
    return PatternFill("solid", fgColor=color)


@lru_cache(maxsize=8)
def align(right=False, wrap=False):
    return Alignment(horizontal="right" if right else "left", vertical="center",
                     wrap_text=wrap, indent=1)


def number_style(label, values):
    if NUMBER.search(label.strip()):
        return "¥"
    if PERCENT.search(label.strip()) and all(v is None or abs(v)<=1 for v in values):
        return "%"
    return "#"


def total(row):
    return any(isinstance(v,str) and TOTAL_LABEL.match(v.strip()) for v in row[:2])


def detail(cell, index, numeric, summed):
    cell.font=font(10, INK if not summed else "0D534D", summed)
    cell.fill=fill(TOTAL if summed else BAND if index%2 else PAPER)
    cell.border=TOP if summed else BOTTOM
    cell.alignment=align(numeric, not numeric)


def header(cell, numeric=False):
    cell.font=font(10, PAPER, True)
    cell.fill=fill(INK)
    cell.alignment=align(numeric,True)


def title(ws, columns, caption, period):
    from .excel import put, width
    end=letter(columns)
    ws.sheet_properties.tabColor=ACCENT
    for i,text in ((1,caption),(2,period)):
        if columns>1:
            ws.merge_cells(f"A{i}:{end}{i}")
        for cell in ws[i]:
            cell.fill=fill(PALE)
        cell=ws.cell(i,1)
        put(cell,text)
        cell.font=font(16,INK,True) if i==1 else font(10,MUTED)
        cell.alignment=align(False,True)
        span=sum(ws.column_dimensions[letter(j)].width for j in range(1,columns+1))
        lines=max(1,math.ceil(width(text)*(1.6 if i==1 else 1.05)/max(1,span-4)))
        ws.row_dimensions[i].height=min(385,(lines*23+14) if i==1 else (lines*17+9))


def table(ws,t,caption,formats):
    from .excel import width, put
    count=len(t.columns)
    numeric=[fmt in formats for fmt in t.formats]
    widths=[]
    for j,label in enumerate(t.columns,1):
        col=j-1
        natural=width(label)+8
        for row in t.rows:
            value=row[col]
            if value is None:
                continue
            if numeric[col] and not isinstance(value, str):
                natural=max(natural,len(f"{value:,.2f}")+6)
            else:
                natural=max(natural,max(map(width,str(value).splitlines()),default=0)+5)
        space=max(16 if numeric[col] else 17, min(natural,50))
        if count<=3:
            space=max(space, 46 if count==1 else 28 if j==1 else 22)
        widths.append(space)
        ws.column_dimensions[letter(j)].width=space
        cell=ws.cell(3,j)
        put(cell,label)
        header(cell,numeric[col])
    title(ws,count,t.title.removesuffix(".xlsx"),caption)
    max_lines=max(math.ceil((width(label)+4)/(space-4)) for label,space in zip(t.columns,widths))
    ws.row_dimensions[3].height=14+max_lines*16
    for i,row in enumerate(t.rows,4):
        summed=total(row)
        lines=1
        for j,(fmt,value) in enumerate(zip(t.formats,row),1):
            cell=ws.cell(i,j)
            put(cell,value)
            detail(cell,i,numeric[j-1],summed)
            if fmt in formats:
                cell.number_format=("#,##0" if fmt=="#" and isinstance(value,(float,int)) and value==int(value)
                                    else formats[fmt])
            elif isinstance(value,str):
                lines=max(lines,sum(max(1,math.ceil(width(v)/(widths[j-1]-4))) for v in value.split("\n")))
        ws.row_dimensions[i].height=min(395,lines*17+(13 if summed else 9))


def grid(ws,page,height,width):
    """Only apply defaults to simple grids without user-specified visual formatting."""
    if (height<2 or width<2 or any(k in page for k in ("image","grid","widths","heights"))
            or any(set(rule)-{"range","format"} for rule in page.get("styles",[]))):
        return
    heading=1
    if page.get("merges"):
        if height<3 or page["merges"] != [f"A1:{letter(width)}1"]:
            return
        heading=2
    labels=[c.value for c in ws[heading]]
    if not all(isinstance(v,str) and v.strip() for v in labels):
        return
    if heading==2:
        ws["A1"].fill=fill(PALE)
        ws["A1"].font=font(16,INK,True)
        ws["A1"].alignment=align(False,True)
        ws["A1"].border=Border()
    ws.sheet_properties.tabColor=ACCENT
    ws.freeze_panes=f"B{heading+1}"
    ws.print_title_rows=f"1:{heading}"
    for row in ws.iter_rows(min_row=heading,max_row=height):
        index=row[0].row
        is_total=total([c.value for c in row[:2]])
        for c in row:
            if index==heading:
                header(c)
                c.border=Border()
                continue
            numeric=c.data_type=="f" or type(c.value) in (int,float)
            detail(c,index-heading-1,numeric,is_total)
            if numeric and c.number_format=="General" and type(c.value) in (int,float):
                c.number_format="#,##0" if int(c.value)==c.value else "#,##0.####"
    for j in range(1,width+1):
        col=ws.column_dimensions[letter(j)]
        col.width=max(16,col.width+3)
    for i in range(1,height+1):
        row=ws.row_dimensions[i]
        minimum=38 if i<heading else 30 if i==heading else 25
        row.height=min(400,max(minimum,row.height+4))
