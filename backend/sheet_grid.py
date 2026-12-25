"""Declarative sheets for forms and mixed layouts. Never accept model-authored formulas."""
from copy import copy
from datetime import date
from decimal import Decimal,DecimalException
from graphlib import CycleError,TopologicalSorter
import re
from statistics import median

from openpyxl import Workbook
from openpyxl.styles import Alignment,Border,Font,Side
from openpyxl.utils import get_column_letter as letter,range_boundaries

from . import excel
from .core import Rule
from .workbook_layout import fill,foreground,number,require

MATH={"add":"+","subtract":"-","multiply":"*","divide":"/"}
AGGREGATES={"sum":sum,"min":min,"max":max,"count":len,"average":lambda x:sum(x)/len(x)}
FONT="Microsoft YaHei"


def rect(ref,height,width,shift=0):
    """Inclusive A1 coordinates. A range must fit the submitted grid, including after filling down."""
    require(isinstance(ref,str) and re.fullmatch(r"[A-Za-z]{1,2}[1-9]\d{0,3}(:[A-Za-z]{1,2}[1-9]\d{0,3})?",ref),
            "请使用当前表内的单元格地址或矩形区域。")
    left,top,right,bottom=range_boundaries(ref.upper())
    top+=shift
    bottom+=shift
    require(1<=left<=right<=width and 1<=top<=bottom<=height,
            f"{ref} 超出了表格范围，请补齐对应行列的空白格或修正地址。")
    return left,top,right,bottom


def addresses(box):
    left,top,right,bottom=box
    for row in range(top,bottom+1):
        for col in range(left,right+1):
            yield f"{letter(col)}{row}"


def address(box):
    x,y,end_x,end_y=box
    first=f"{letter(x)}{y}"
    return first if x==end_x and y==end_y else first+f":{letter(end_x)}{end_y}"


def merges(ws,ranges,height,width):
    seen=set()
    covered=set()
    for ref in ranges:
        box=rect(ref,height,width)
        require(box[0]!=box[2] or box[1]!=box[3],f"{ref} 是单个单元格，无需合并。")
        cells=addresses(box)
        anchor=next(cells)
        require(anchor not in seen,f"{ref} 与其他合并区域重叠。")
        seen.add(anchor)
        for key in cells:
            require(key not in seen,f"{ref} 与其他合并区域重叠。")
            require(ws[key].value in (None,"") or isinstance(ws[key].value,str) and ws[key].value==ws[anchor].value,
                    f"合并 {ref} 会覆盖 {key} 的内容。请保留这一格或更正合并范围。")
            covered.add(key)
            seen.add(key)
        ws.merge_cells(address(box))
    return covered


def expression(op,refs,values):
    """Return the same operation as an Excel formula and as an exact preview number."""
    args=",".join(refs)
    if op in AGGREGATES:
        data=[n for n in values if n is not None]
        value=AGGREGATES[op](data) if data or op=="count" else None
        func=op.upper()+"("+args+")"
        return ("="+func if op=="count" else f'=IF(COUNT({args})=0,"",{func})'),value
    a,b=values
    left,right=refs
    value=None
    if a is not None and b is not None:
        if op=="multiply":value=a*b
        if op=="add":value=a+b
        if op=="subtract":value=a-b
        if op=="divide" and b:value=a/b
    missing=f"COUNT({args})<2"
    if op=="divide":missing=f"OR({missing},{right}=0)"
    return f'=IF({missing},"",{left}{MATH[op]}{right})',value


def check_totals(plan):
    """Reject a sum of detail and subtotal, including intersecting subtotal ranges."""
    subtotals={k:args for k,(op,_,args) in plan.items() if op=="sum"}
    if not subtotals:return
    roots={k for k,(op,_,args) in plan.items() if op in ("sum","add") and any(a in subtotals for a in args)}
    # A parent checks all of its nested subtotals in one pass. Leave products,
    # differences and ratios intact: distinct lines may share a price or a rate.
    roots.difference_update(ref for k in tuple(roots) for ref in plan[k][2] if ref in subtotals)
    for key in roots:
        pending=list(plan[key][2])
        seen=set()
        while pending:
            ref=pending.pop()
            require(ref not in seen,f"{key} 重复汇总了 {ref}。请只合计明细或互不重叠的小计。")
            seen.add(ref)
            if ref in subtotals:pending.extend(subtotals[ref])


def calculate(ws,items,height,width,covered):
    """Check dependencies before writing so a subtotal may reference other calculated cells."""
    plan={}
    cost=0
    for item in items:
        op=item["op"]
        target=item["target"]
        col,start,end,last=rect(target,height,width)
        require(col==end,"一组公式只能填写一列，请将不同列的算法分开。")
        require(op in MATH or op in AGGREGATES,"不支持该计算方式，请选用工具中的运算。")
        require(len(item["inputs"])==(2 if op in MATH else 1),"加减乘除需要两个单元格，汇总使用一个连续区域。")
        for row in range(start,last+1):
            key=letter(col)+str(row)
            require(key not in plan and key not in covered and ws[key].value in (None,""),
                    f"{key} 已有内容、公式或位于合并格内。请将结果位置留空。")
            require(ws[key].number_format not in ("@","yyyy-mm-dd"),
                    f"{key} 是计算结果，请使用数值、金额或百分比格式。")
            boxes=[rect(ref,height,width,row-start) for ref in item["inputs"]]
            if op in MATH:
                require(all(a==c and b==d for a,b,c,d in boxes),"加减乘除的输入请分别指定单个单元格。")
            cost+=sum((c-a+1)*(d-b+1) for a,b,c,d in boxes)
            require(cost<=650000,"公式引用区域重复过多，请使用分段小计。")
            refs=[address(b) for b in boxes]
            inputs=[k for b in boxes for k in addresses(b)]
            require(not set(inputs)&covered,"计算范围涉及合并区域的非首格，请按实际数据行引用。")
            plan[key]=(op,refs,inputs)
    graph=TopologicalSorter({cell:{k for k in args if k in plan} for cell,(_,_,args) in plan.items()})
    try:order=list(graph.static_order())
    except CycleError:require(False,"公式存在循环引用，请让合计只引用明细，勿包含结果格本身。")
    check_totals(plan)
    values={}
    for key in order:
        op,refs,inputs=plan[key]
        operands=[]
        for k in inputs:
            if k in plan:
                operands.append(values[k])
                continue
            raw=ws[k].value
            if isinstance(raw,str) and not raw.strip():raw=None
            require(raw is None or isinstance(raw,(int,float,Decimal)),f"{k} 不是数值，请核对单元格或使用数值格式。")
            operands.append(None if raw is None else Decimal(str(raw)))
        try:
            formula,n=expression(op,refs,operands)
            require(n is None or abs(n)<Decimal("1e308"),"计算结果超出了 Excel 数值范围。")
        except DecimalException:require(False,"请核对输入数字的单位和量级。")
        ws[key].value=formula
        if ws[key].number_format=="General" and op=="divide":ws[key].number_format="0.00"
        values[key]=n
    return {cell:n for cell,n in values.items() if n is not None},len(plan)


def border(kind):
    if kind=="none":return Border()
    edge=Side(style="medium" if kind=="medium" else "thin",color="D5DCE2" if kind=="light" else "363636")
    return Border(left=edge,right=edge,top=edge,bottom=edge)


def set_format(cell,rule):
    fmt=rule.get("format")
    if not fmt:return
    if fmt=="text":
        if cell.value is not None:excel.put(cell,str(cell.value))
        cell.number_format="@"
    elif fmt=="date":
        if isinstance(cell.value,str) and cell.value:
            try:cell.value=date.fromisoformat(cell.value)
            except ValueError:require(False,f"{cell.coordinate} 的日期请用 YYYY-MM-DD，日期区间请保留文本。")
        cell.number_format="yyyy-mm-dd"
    else:
        if isinstance(cell.value, str):
            try:
                cell.value = number(cell.value)
            except Rule as exc:
                sheet = cell.parent
                page = sheet.parent.worksheets.index(sheet)
                position = f"{sheet.title}!{cell.coordinate}"
                error = Rule(f"{position} 在 {rule['range']} 数值区域内。{exc.message}"
                             "若该格是说明文字，请缩小样式区域。", 422, exc.code)
                error.location = dict(sheet=sheet.title, cell=cell.coordinate, area=rule["range"],
                                      path=f"/worksheets/{page}/cells/{cell.row-1}/{cell.column-1}",
                                      actual="string", expected="number|null")
                raise error from exc
        places=0 if fmt=="integer" else rule.get("decimals",2)
        cell.number_format=("#,##0" if fmt=="money" else "0")+("."+"0"*places if places else "")+("%" if fmt=="percent" else "")


def style_cells(ws,rules,height,width):
    area=0
    explicit_colors=set()
    for rule in rules:
        x,y,xx,yy=rect(rule["range"],height,width)
        area+=(xx-x+1)*(yy-y+1)
        require(area<=650000,"格式区域过多，请合并使用相同样式的相邻区域。")
        bg=fill(rule["fill"]) if "fill" in rule else None
        edge=border(rule["border"]) if "border" in rule else None
        color=rule.get("color","").strip().lstrip("#")
        if bg and not color:color=foreground(bg)
        for cells in ws.iter_rows(min_row=y,max_row=yy,min_col=x,max_col=xx):
            for cell in cells:
                if bg:cell.fill=bg
                if edge is not None:cell.border=edge
                if color or "bold" in rule or "size" in rule:
                    font=copy(cell.font)
                    if "color" in rule:explicit_colors.add(cell.coordinate)
                    if color and ("color" in rule or cell.coordinate not in explicit_colors):font.color=color
                    if "size" in rule:font.size=rule["size"]
                    if "bold" in rule:font.bold=rule["bold"]
                    cell.font=font
                if "align" in rule:cell.alignment=Alignment(horizontal=rule["align"],vertical="center",wrap_text=True)
                set_format(cell,rule)


def dimensions(ws,page,width,height,cache):
    widths=page.get("widths",[])
    heights=page.get("heights",[])
    require(not widths or len(widths)==width,"列宽数量与实际列数不符，请逐列给出或省略 widths。")
    require(not heights or len(heights)==height,"行高数量与实际行数不符，请逐行给出或省略 heights。")
    merged={m.start_cell.coordinate:m for m in ws.merged_cells.ranges}
    # Use one scale for both axes, even on short forms with just two columns.
    scale=None
    if widths and heights and median(widths)>=35:
        scale=max(22/median(heights),min(1,56/median(heights),240/median(widths)))
    sizes=[]
    for j in range(width):
        natural=widths[j]*scale/8 if scale else 16*width*widths[j]/sum(widths) if widths else 12
        for cell in ws[letter(j+1)]:
            if cell.coordinate in merged or cell.value is None:continue
            value=cache.get(cell.coordinate,"") if cell.data_type=="f" else cell.value
            if isinstance(value,(int,float,Decimal)):
                length=len(str(int(abs(value))))+7
            else:length=max((excel.width(s) for s in str(value).splitlines()),default=0)+3
            natural=max(natural,min(length,20 if widths else 36))
        sizes.append(round(min(70,max(7,natural)),1))
        ws.column_dimensions[letter(j+1)].width=sizes[-1]
    unit=median(heights) if heights else 1
    for i,row in enumerate(ws.rows):
        size=heights[i]*scale*.75 if scale else max(17,17*heights[i]/unit) if heights else 18
        for cell in row:
            if cell.value is None or cell.data_type=="f":continue
            span=merged.get(cell.coordinate)
            available=sum(sizes[cell.column-1:span.max_col if span else cell.column])
            factor=float(cell.font.size or 10)/10
            lines=sum(1+int(excel.width(s)*factor/max(available-1,1)) for s in str(cell.value).split("\n"))
            size=max(size,lines*16*factor/(span.size["rows"] if span else 1))
        ws.row_dimensions[i+1].height=min(400,round(size,1))


def draw(ws,page,width,height):
    grid=page.get("grid","light")
    fonts=Font(name=FONT,size=10,color="000000")
    rule=border(grid)
    align=Alignment(horizontal="general",vertical="center",wrap_text=True)
    ws.sheet_view.showGridLines=False
    ws.sheet_properties.pageSetUpPr.fitToPage=True
    ws.page_setup.fitToWidth=1
    ws.page_setup.fitToHeight=0
    ws.page_setup.orientation="landscape" if width>=6 else "portrait"
    for i,row in enumerate(page["cells"],1):
        for j in range(1,width+1):
            cell=ws.cell(i,j)
            if j<=len(row):excel.put(cell,row[j-1])
            cell.font=fonts
            cell.alignment=align
            cell.border=rule
    style_cells(ws,page.get("styles",[]),height,width)
    covered=merges(ws,page.get("merges",[]),height,width)
    cache,count=calculate(ws,page.get("calculations",[]),height,width,covered)
    dimensions(ws,page,width,height,cache)
    from .report_style import grid as style_grid
    style_grid(ws,page,height,width)
    return cache,f"{ws.title} {height} 行 {width} 列，{len(ws.merged_cells.ranges)} 个合并区域，{count} 个公式"


def render(pages,trial=False):
    """Build precisely the submitted grid. Header positions and data names are not inferred here."""
    book=Workbook()
    book.remove(book.active)
    book.properties.creator="君如协同"
    book._named_styles["Normal"].font=Font(name=FONT,size=10)
    require(0<len(pages)<=30,"请提供工作表。")
    cache=[]
    notes=[]
    size=0
    for page in pages:
        name=page["name"].strip()
        require(0<len(name)<=31 and name.strip("'")==name and not re.search(r"[\\/?*\[\]:\x00-\x1f]",name),
                "请使用不含特殊字符、最多 31 个字符的工作表名称。")
        require(name.casefold() not in {n.casefold() for n in book.sheetnames},"工作表名称重复，请按内容区分。")
        matrix=page["cells"]
        width=max(map(len,matrix),default=0)
        height=len(matrix)
        size+=height*width
        require(size<=650000 and 1<=width<=40 and 1<=height<=2000,"请核对工作表的行列范围。")
        require(all(v is None or isinstance(v,str) or type(v) in (int,float) and abs(v)<1e15
                    for row in matrix for v in row),"请传有限数字，长编号使用文本。")
        ws=book.create_sheet(name)
        if trial:ws.oddHeader.left.text="模拟数据"
        try:
            values,note=draw(ws,page,width,height)
        except Rule as exc:
            if hasattr(exc, "location"):
                raise
            raise Rule(f"工作表「{name}」{exc.message}", exc.status, exc.code) from exc
        cache.append(values)
        notes.append(note)
    raw=excel.checked_template(book,cache)
    return raw,(f"已生成并复核 {len(notes)} 张工作表。"+"。".join(notes))[:800]
