"""Worksheet layouts for create_workbook. Only server-authored arithmetic is executable."""
from decimal import Decimal
import re
from statistics import median

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as letter
from openpyxl.worksheet.page import PageMargins

from . import excel
from .core import need

AD_COLUMNS=("日期","工具","消耗","点击次数","点击成本","询盘量","询盘转化率","询盘成本")
AD_ALIASES={"广告工具":"工具","投放工具":"工具","广告消耗":"消耗","点击":"点击次数",
            "平均点击成本":"点击成本","广告询盘":"询盘量","询盘":"询盘量","转化率":"询盘转化率",
            "统计周期":"日期","投放日期":"日期","时间段":"日期"}
AD_RATIOS=(("点击成本","消耗","点击次数"),("询盘转化率","询盘量","点击次数"),("询盘成本","消耗","询盘量"))
MISSING={"","-","—","未返回","未返回记录","无数据","暂无数据","未投放","暂无记录","无投放记录","不适用"}
TOTAL=re.compile(r"^(?:总计|合计|小计)(?:[（(].*[)）])?$")


def require(ok,message):
    # All layout errors are raised before writing to a member's file area.
    need(ok,message,422,"WORKBOOK_LAYOUT")


def ad_column(name):
    label=re.sub(r"[（(](?:元|次|条|%)[）)]$","",name.strip())
    return AD_ALIASES.get(label,label)


def split_column(headers,layout):
    if layout.get("sheet_by"):return layout["sheet_by"]
    if len(layout.get("sheets",[]))>1:
        # Older multi-page shop exports supplied ordered styles but no sheet_by.
        return next((h for h in ("店铺","店铺名称") if h in headers),None)
    return None


def ad_template(table,layout,windows):
    """Fill omitted calculated columns of an eight-column monitor from raw counts."""
    sizes={len(s["widths"]) for s in layout.get("sheets",[]) if s.get("widths")}
    if sizes!={len(AD_COLUMNS)} or not table.rows:return table
    keys=list(map(ad_column,table.columns))
    group=split_column(table.columns,layout)
    if group and group not in keys:return table
    expected=([group] if group else [])+list(AD_COLUMNS)
    if not {"工具","消耗","点击次数","询盘量"}<=set(keys) or set(keys)-set(expected) or len(set(keys))!=len(keys):
        return table
    period=None
    if len(windows)==1:
        dates=next(iter(windows)).split(" 至 ")
        if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}",d) for d in dates):
            period="-".join(d[5:].replace("-",".") for d in dates) if dates[0][:4]==dates[-1][:4] else " 至 ".join(dates)
    if "日期" not in keys:
        require(period,"请给出各行的统计日期，不能把不同投放时段合成一个日期。")
    elif table.rows and not any(r[keys.index("日期")] for r in table.rows):
        require(period,"请先核对统计日期，不能把不同投放时段合成一个日期。")
        index=keys.index("日期")
        table=excel.custom(table.columns,[row[:index]+[period]+row[index+1:] for row in table.rows],table.title)
    if len(keys)==len(expected):return table
    columns=[table.columns[keys.index(k)] if k in keys else k for k in expected]
    rows=[[r[keys.index(k)] if k in keys else period if k=="日期" else None for k in expected] for r in table.rows]
    return excel.custom(columns,rows,table.title)


def number(value, *, location=""):
    if value is None or isinstance(value,str) and value.strip() in MISSING:return None
    if isinstance(value,str):
        raw=value.strip().replace("，",",")
        require(re.fullmatch(r"[¥￥]?-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?",raw),
                "计算列请传数字，缺少数据传 null。"+(f" 位置 {location}。" if location else ""))
        value=Decimal(raw.lstrip("¥￥").rstrip("%").replace(",",""))/(100 if raw.endswith("%") else 1)
    require(abs(value)<10**15,"计算列金额过大，请检查单位。")
    return Decimal(str(value))


def groups(table,layout):
    """Partition rows in first-seen order. Never infer a group from a number or filename."""
    headers=table.columns.copy()
    split=split_column(headers,layout)
    require(not split or split in headers and len(headers)>1,"分表字段必须是表头中的一列。")
    at=headers.index(split) if split else None
    if split:headers.pop(at)
    pages={} if split else {"":[]}
    for row in table.rows:
        label=row[at] if split else ""
        if split:
            require(isinstance(label,str) and label.strip(),"请在分表列的每一行填写所属名称，包括本表总计行。")
            label=label.strip()
            if split in ("店铺","店铺名称"):label=label.removeprefix("1688") or label
        pages.setdefault(label,[]).append(row[:at]+row[at+1:] if split else row.copy())
    styles=layout.get("sheets",[])
    require(0<len(pages)<=30,"请提供有数据的工作表，最多 30 张。")
    require(len(styles)<=len(pages),"模板数多于工作表数，请在同一次制表中传入所有分组并指定 sheet_by。")
    # A source report may be sorted by spend rather than the template order.
    order=[item.get("name","") for item in styles]
    if split in ("店铺","店铺名称"):order=[k.removeprefix("1688") for k in order]
    if len(order)!=len(pages) or set(order)!=set(pages):order=list(pages)
    for i,key in enumerate(order):
        style=styles[i] if i<len(styles) else {}
        if len(styles)==1 and not styles[0].get("name"):style=styles[0]
        name=style.get("name") or key or table.title
        if split in ("店铺","店铺名称") and style.get("name"):
            require(style["name"].removeprefix("1688").removesuffix("店")==key.removesuffix("店"),
                    "分表顺序与店铺列不符，请按每家店在数据中首次出现的顺序设置表名。")
        name=re.sub(r"[\x00-\x1f\\/?*\[\]:]"," ",name).strip(" '")[:31].rstrip(" '")
        require(name,"请提供有效的工作表名称。")
        if style.get("title_fill") and not style.get("heading"):
            style=style|{"heading":table.title.removesuffix(".xlsx")}
        yield name,headers,pages[key],style


def prepare(headers,rows,layout):
    """Use the column meanings, never a particular file, date, shop order or row count."""
    keys=list(map(ad_column,headers))
    # Extra dimensions must retain the metric checks, without borrowing the
    # per-store monitor's merged dates or appending an unrequested total.
    ad=set(AD_COLUMNS)<=set(keys) and len(set(keys))==len(keys)
    monitor=ad and len(keys)==len(AD_COLUMNS)
    def column(label):
        if label in headers:return headers.index(label)
        require(ad and ad_column(label) in keys,"模板中的列名与数据表头不一致，请核对。")
        return keys.index(ad_column(label))
    def columns(key):
        return {column(name) for name in layout.get(key,[])}
    merge=columns("merge")
    sums=columns("sums")
    amounts=columns("amounts")
    rates=columns("percentages")
    ratios={column(r["column"]):(column(r["numerator"]),column(r["denominator"])) for r in layout.get("ratios",[])}
    require(len(ratios)==len(layout.get("ratios",[])),"每个比率列只能指定一种算法。")
    label=next((i for i in range(len(headers)) if i not in merge),0)
    if ad:
        label=keys.index("工具")
        if monitor and "merge" not in layout:merge.add(keys.index("日期"))
        # Some models enter a period just once, as it appears in a merged cell.
        date_col=keys.index("日期")
        if date_col in merge:
            for n,row in enumerate(rows):
                if n and row[date_col] in (None,""):row[date_col]=rows[n-1][date_col]
        sums.update(map(column,("消耗","点击次数","询盘量")))
        amounts.update(map(column,("消耗","点击成本","询盘成本")))
        rates.add(column("询盘转化率"))
        ratios.update({column(c):(column(a),column(b)) for c,a,b in AD_RATIOS})
    divisors={i for pair in ratios.values() for i in pair}
    calculated=set(ratios)
    require(not (calculated & (divisors|sums) or merge & (sums|divisors|calculated|amounts|rates) or amounts & rates),
            "合并列不能参与计算。除法请使用原始数字列，金额和百分比不能是同一列。")
    is_total=lambda r:bool(TOTAL.fullmatch(str(r[label]).strip()))
    total=bool(rows and is_total(rows[-1]))
    if sums or calculated:
        require(not any(is_total(row) for row in (rows[:-1] if total else rows)),
                "每张表只在末行保留一次合计，请勿同时传小计和全店合计。")
        if rows and not total and layout.get("add_total",monitor):
            require(label not in sums|divisors|calculated|rates|amounts|merge,"请保留一列文字作为合计标签。")
            row=[None]*len(headers)
            row[label]="总计"
            for i in merge:
                if all(r[i]==rows[0][i] for r in rows):row[i]=rows[0][i]
            rows.append(row)
            total=True
    require(not total or len(rows)>1,"请补充合计对应的明细行。")
    for row_index,row in enumerate(rows,1):
        if ad and isinstance(row[label],str):
            row[label]=re.sub(r"[（(](?:本期)?(?:未返回|无投放|暂无)(?:记录|数据)?[）)]$","",row[label])
        for i in (sums|divisors|amounts|rates)-calculated:
            if total and row is rows[-1] and i in sums:continue
            row[i]=number(row[i],location=f"第{row_index}行「{headers[i]}」列")
    return ad,label,merge,sums,amounts,rates,ratios,total


def merge_runs(ws,rows,i,first):
    """Only adjacent, equal, non-empty keys may share one vertically centred cell."""
    start=0
    runs=0
    while start<len(rows):
        key=rows[start][i]
        stop=start+1
        if key not in (None,""):
            while stop<len(rows) and rows[stop][i]==key:stop+=1
        if stop>start+1:
            ws.merge_cells(start_row=start+first,end_row=stop+first-1,start_column=i+1,end_column=i+1)
            ws.cell(start+first,i+1).alignment=Alignment(horizontal="center",vertical="center",wrap_text=True)
            runs+=1
        start=stop
    return runs


def formulas(ws,rows,first,sums,ratios,total):
    """Calculate rollups from raw inputs, with cached numbers for previews."""
    cache={}
    for offset,row in enumerate(rows):
        r=first+offset
        if total and row is rows[-1]:
            for i in sums:
                col=letter(i+1)
                cells=f"{col}{first}:{col}{r-1}"
                values=[v[i] for v in rows[:-1] if v[i] is not None]
                row[i]=sum(values,Decimal(0)) if values else None
                ws.cell(r,i+1).value=f'=IF(COUNT({cells})=0,"",SUM({cells}))'
                if values:cache[f"{col}{r}"]=row[i]
        for i,(a,b) in ratios.items():
            num,den=f"{letter(a+1)}{r}",f"{letter(b+1)}{r}"
            cell=ws.cell(r,i+1)
            cell.value=f'=IF(OR({num}="",{den}=0,{den}=""),"",{num}/{den})'
            if row[a] is not None and row[b]:cache[cell.coordinate]=row[a]/row[b]
    return cache


def fill(color):
    return PatternFill("solid",fgColor=color.strip().lstrip("#").upper())

def foreground(bg):
    rgb=bg.fgColor.rgb[-6:]
    luminance=sum(int(rgb[j:j+2],16)*w for j,w in ((0,.299),(2,.587),(4,.114)))
    return "000000" if luminance>145 else "FFFFFF"


def draw(ws,headers,rows,style,layout):
    ad,label,merge,sums,amounts,rates,ratios,total=prepare(headers,rows,layout)
    heading=style.get("heading")
    first=3 if heading else 2
    last=first+len(rows)-1
    ws.sheet_view.showGridLines=False
    ws.sheet_properties.pageSetUpPr.fitToPage=True
    ws.page_setup.orientation="landscape"
    ws.page_setup.fitToWidth=1
    ws.page_setup.fitToHeight=0
    ws.page_margins=PageMargins(left=.3,right=.3,top=.45,bottom=.45)
    font=Font(name="微软雅黑",size=10,color="000000")
    mid=Alignment(horizontal="center",vertical="center",wrap_text=True)
    left=Alignment(horizontal="left",vertical="center",wrap_text=True)
    if heading:
        if len(headers)>1:ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=len(headers))
        excel.put(ws["A1"],heading)
        ws["A1"].alignment=mid
        ws["A1"].fill=fill(style.get("title_fill","FFFFFF"))
        ws["A1"].font=Font(name="微软雅黑",size=10,color=foreground(ws["A1"].fill))
        ws.row_dimensions[1].height=17
    grid=style.get("grid","full")
    def border(color):
        line=Side(style="thin",color=color)
        return Border(left=line,right=line,top=line,bottom=line)
    dark=border("000000")
    light=border("DDDDDD")
    head=fill(style.get("header_fill","FFFFFF"))
    title_font=Font(name="微软雅黑",size=10,color=foreground(head))
    bottom=fill(style.get("total_fill","FFFFFF"))
    bottom_font=Font(name="微软雅黑",size=10,color=foreground(bottom))
    ws.row_dimensions[first-1].height=18
    sizes=style.get("widths",[])
    defaults=dict(zip(AD_COLUMNS,[13.5,25,16,13,20,13,22,20]))
    widths=[]
    for j,name in enumerate(headers,1):
        cell=ws.cell(first-1,j)
        excel.put(cell,name)
        cell.fill=head
        cell.font=title_font
        cell.alignment=left if ad and j==1 else mid
        if grid!="none":cell.border=dark
        width=defaults[ad_column(name)] if ad and ad_column(name) in defaults else 15
        if len(sizes)==len(headers):width=round(16*len(sizes)*sizes[j-1]/sum(sizes),1)
        texts=[excel.width(row[j-1]) for row in rows if isinstance(row[j-1],str)]
        width=min(56,max(width,excel.width(name)+3,12,min(36,max(texts,default=0)+2)))
        widths.append(width)
        ws.column_dimensions[letter(j)].width=width
    if heading:ws.row_dimensions[1].height=17*min(12,1+excel.width(heading)//sum(widths))
    heights=style.get("heights",[])
    unit=median(heights) if heights else 1
    for offset,row in enumerate(rows):
        r=first+offset
        lines=1
        for i,value in enumerate(row):
            cell=ws.cell(r,i+1)
            if i not in ratios and not (i in sums and total and r==last):excel.put(cell,value)
            cell.font=font
            align=style.get("label_align","left" if grid=="labels" and offset else "center")
            cell.alignment=left if i==label and align=="left" else mid
            if grid!="none":cell.border=dark if grid=="full" or grid=="labels" and i<=label else light
            if total and r==last and i not in merge and (not style.get("total_label_only") or i==label):
                cell.fill=bottom
                cell.font=bottom_font
            if i in rates:cell.number_format="0.00%"
            elif i in amounts or i in ratios:cell.number_format="0.00"
            elif ad and i in sums:cell.number_format="0"
            elif isinstance(value,str):
                lines=max(lines,1+value.count("\n")+int(excel.width(value)//widths[i]))
        relative=heights[offset]/unit if len(heights)==len(rows) else 1
        ws.row_dimensions[r].height=max(17*min(lines,20),min(68,round(17*relative,1)))
    cache=formulas(ws,rows,first,sums,ratios,total)
    merged=[headers[i] for i in sorted(merge) if merge_runs(ws,rows,i,first)]
    detail=f"{ws.title} {len(headers)} 列，{len(rows)} 行"
    if merged:detail+="，已纵向合并"+"、".join(merged)
    if heading:detail+="，有通栏标题"
    if total and sums:detail+="，合计按明细求和"
    if ratios:detail+=f"，{len(ratios)} 列按公式计算"
    if ad and total:
        for i in sorted(sums):
            value=rows[-1][i]
            if value is not None:
                detail+="，"+headers[i]+(f"{value:.2f}" if i in amounts else str(value))
    return cache,detail


def render(table,layout,trial=False):
    book=Workbook()
    book._named_styles["Normal"].font=Font(name="Microsoft YaHei",size=10)
    book.remove(book.active)
    book.properties.creator="君如协同"
    caches=[]
    descriptions=[]
    for name,headers,rows,style in groups(table,layout):
        require(name.casefold() not in {v.casefold() for v in book.sheetnames},"工作表名称重复，请使用不同名称。")
        ws=book.create_sheet(name)
        if trial:ws.oddHeader.left.text="模拟数据"
        values,detail=draw(ws,headers,rows,style,layout)
        descriptions.append(detail)
        caches.append(values)
    raw=excel.checked_template(book,caches)
    summary=f"已生成并复核 {len(caches)} 张工作表。"+"。".join(descriptions)
    return raw,summary[:800]

