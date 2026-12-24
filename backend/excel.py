"""XLSX serialization for authorized tables. No formula, macro or URL supplied by users is executable."""
from io import BytesIO
from xml.etree import ElementTree as XML
from zipfile import ZipFile, ZIP_DEFLATED
import math
import re
import unicodedata
from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.dimensions import ColumnDimension
from openpyxl.worksheet.page import PageMargins
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from .core import Rule, need
from .grids import Table

MIME="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CHARTS={"bar":BarChart,"line":LineChart,"pie":PieChart}
FORMATS={"¥":'#,##0.00;[Red](#,##0.00);0.00',"#":'#,##0.####',"％":'0.00%',"%":'0.00%'}
PRESETS={"ad_sources":("bar","投放来源","广告消耗"),"online_sources":("bar","投放来源","成交金额"),
         "ad_tools":("bar","投放工具","广告消耗"),"online_trend":("line","月份","成交金额"),
         "insights":("line","月份","当月业绩"),"products":("bar","产品","当月业绩"),
         "manager":("bar","销售","当月业绩"),"plans":("bar","销售","销售目标"),
         "channels":("bar","渠道","当月业绩"),"online":("bar","店铺","成交金额")}

def custom(columns,rows,title):
    need(isinstance(columns,list) and 1<=len(columns)<=40 and len(set(columns))==len(columns)
         and all(isinstance(c,str) and c.strip() and len(c)<=64 for c in columns),"请提供不重复的表头")
    need(isinstance(rows,list) and len(rows)<=2000 and all(isinstance(r,list) and len(r)==len(columns) for r in rows),
         "每行数据应与表头等长，最多 2000 行")
    numeric=lambda v: type(v) in (int,float) and abs(v)<1e15 and math.isfinite(v)
    need(all(v is None or numeric(v) or isinstance(v,str) and len(v)<=4000 for row in rows for v in row),
         "仅支持文本和有限数字，长编号请传为文本")
    fmts=["#" if any(numeric(r[i]) for r in rows) and all(r[i] is None or numeric(r[i]) for r in rows) else "s"
          for i in range(len(columns))]
    return Table("custom",title,columns,rows,fmts,[""]*len(columns))

def chart_data(t,kind="bar",x="",y="",title=""):
    need(kind in CHARTS and t.rows,"没有可用于绘图的数据")
    x=x or t.columns[0]
    numbers=[col for col,form in zip(t.columns,t.formats) if form!="s" and col!=x]
    y=y or (numbers[0] if numbers else "")
    if t.key == "custom" and x in t.columns and y in t.columns and y != x and y not in numbers:
        col = t.columns.index(y)
        for row, values in enumerate(t.rows):
            value = values[col]
            if value is None or type(value) in (int, float):
                continue
            error = Rule(f"绘图数据第 {row+1} 行、第 {col+1} 列需要数值或 null。"
                         "请根据原始资料改值或更换数值列。", 422, "CHART_DATA")
            error.location = dict(path=f"/rows/{row}/{col}", actual="string", expected="number|null")
            raise error
    if t.key == "custom" and (x not in t.columns or y not in numbers):
        field = "x" if x not in t.columns else "y"
        error = Rule("请用 x 指定表内的分类列，y 指定不同的数值列，列名须与表头一致。",
                     422, "CHART_DATA")
        error.location = dict(path="/"+field, expected="column" if field=="x" else "numeric_column")
        raise error
    need(x in t.columns and y in numbers,"请选择表内的分类列和数值列")
    ix=t.columns.index(x);iy=t.columns.index(y)
    # The exported table starts in row 4. Labels may repeat, and rows with
    # missing cells are deliberately absent from the plot.
    points = [dict(label=str(row[ix])[:100], value=row[iy], source_row=n)
              for n, row in enumerate(t.rows, 4) if row[ix] is not None and row[iy] is not None]
    need(points and len(points)<= (16 if kind=="pie" else 120),"没有有效数值或分类太多，请先汇总")
    if kind=="pie":need(all(p["value"]>=0 for p in points) and sum(p["value"] for p in points)>0,"饼图需要非负数值且合计大于零")
    return dict(title=(title or t.title+" · "+y)[:90],kind=kind,x=x,y=y,format=t.formats[iy],points=points)

def chart_row(raw, chart, index):
    """Read the referenced row from a server-generated chart, with no new data query."""
    from openpyxl import load_workbook

    need(0 <= index < len(chart["points"]), "请选择图表中的有效数据点。")
    point = chart["points"][index]
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    try:
        sheet = book.active
        rows = sheet.iter_rows(min_row=3)
        headers = [cell.value for cell in next(rows)]
        need(chart["x"] in headers and chart["y"] in headers, "原工作表缺少图表字段。", 409)
        ix, iy = headers.index(chart["x"]), headers.index(chart["y"])
        # Older encrypted charts have no source_row. Keep their original
        # plotted order, skipping blanks exactly as chart_data did.
        ordinal = 0
        for number, row in enumerate(rows, 4):
            if "source_row" in point:
                if number != point["source_row"]:
                    continue
            else:
                if row[ix].value is None or row[iy].value is None:
                    continue
                ordinal += 1
                if ordinal != index + 1:
                    continue
            value = row[iy].value
            need(isinstance(value, (float, int)) and math.isclose(value, point["value"], rel_tol=1e-12),
                 "该数据点与原工作表不一致，请打开文件核对。", 409)
            fields = []
            for name, cell in zip(headers, row):
                fmt = next((k for k, v in FORMATS.items() if cell.number_format == v), "")
                fields.append({"label": name, "value": cell.value, "format": "%" if fmt == "％" else fmt})
            return {"sheet": sheet.title, "row": number, "fields": fields}
        need(False, "原工作表没有对应的数据行。", 409)
    finally:
        book.close()


def put(cell,value):
    if isinstance(value,str):
        cell.value=ILLEGAL_CHARACTERS_RE.sub("",value)[:32767]
        cell.data_type="s"
    else:cell.value=value

def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in ("F","W") else 1 for c in str(s or ""))

def cache_formulas(blob,sheets):
    """Supply the server's results to read-only viewers without replacing live formulas."""
    values={f"xl/worksheets/sheet{i}.xml":dict(cells) for i,cells in enumerate(sheets,1) if cells}
    if not values:return blob
    out=BytesIO()
    ns="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with ZipFile(BytesIO(blob)) as src,ZipFile(out,"w",compression=ZIP_DEFLATED) as dst:
        for path in src.namelist():
            xml=src.read(path)
            if path in values:
                pending=values.pop(path)
                tree=XML.fromstring(xml)
                for cell in tree.iter(ns+"c"):
                    addr=cell.get("r")
                    if addr not in pending:continue
                    need(cell.find(ns+"f") is not None,"工作簿公式位置不符。")
                    val=cell.find(ns+"v")
                    if val is None:val=XML.SubElement(cell,ns+"v")
                    val.text=str(pending.pop(addr))
                need(not pending,"工作簿公式位置不符。")
                xml=XML.tostring(tree,encoding="utf-8",xml_declaration=True)
            dst.writestr(path,xml)
    need(not values,"工作表数量不符。")
    return out.getvalue()

def checked_template(book,caches):
    """Validate serialized sheet structure and cached results before publishing a file."""
    from openpyxl import load_workbook
    stream=BytesIO()
    book.save(stream)
    raw=cache_formulas(stream.getvalue(),caches)
    verify=load_workbook(BytesIO(raw),data_only=True,keep_links=False)
    try:
        need(verify.sheetnames==book.sheetnames and len(caches)==len(verify.sheetnames),"工作表清单核对失败。")
        for original,saved,cache in zip(book,verify,caches):
            need(original.merged_cells.ranges==saved.merged_cells.ranges and
                 original.max_column==saved.max_column and original.max_row==saved.max_row,
                 "表格范围或合并单元格核对失败。")
            for row in saved:
                for cell in row:
                    need(cell.data_type!="e" and not getattr(cell,"hyperlink",None),"工作簿中有错误值或外部链接。")
            for addr,want in cache.items():
                got=saved[addr].value
                need(type(got) in (int,float) and math.isclose(got,float(want),rel_tol=1e-12,abs_tol=1e-12),
                     "工作簿公式结果核对失败。")
    finally:verify.close()
    return raw

def workbook(tables,month,trial=True,chart=None,*,focus=0):
    need(tables and len(tables)<=30 and sum(len(t.rows)*len(t.columns) for t in tables)<=650000,
         "导出内容过多，请缩小统计范围")
    book=Workbook();book.remove(book.active)
    book.properties.creator="君如协同"
    band=PatternFill("solid",fgColor="F1F7F8")
    teal=PatternFill("solid",fgColor="087E74")
    navy=PatternFill("solid",fgColor="143348")
    head=Font(name="微软雅黑",bold=True,color="FFFFFF",size=11)
    for t in tables:
        title=re.sub(r"[\\/?*\[\]:]"," ",t.title).strip(" '")[:31] or "数据"
        ws=book.create_sheet(title)
        ws.sheet_view.showGridLines=False;ws.freeze_panes="B4" if len(t.columns)>1 else "A4"
        end=get_column_letter(len(t.columns))
        ws.merge_cells("A1:"+end+"1");ws.merge_cells("A2:"+end+"2")
        for row in [1,2]:
            for cell in ws[row]:cell.fill=navy if row==1 else band
        put(ws["A1"],t.title)
        ws["A1"].font=Font(name="微软雅黑",bold=True,color="FFFFFF",size=15)
        ws.row_dimensions[1].height=34;ws.row_dimensions[2].height=23;ws.row_dimensions[3].height=27
        period="全量可见" if t.key in ("clients","drafts","files","connections","models","staff","skills","agents","permissions","assistant_access","stores") else month
        unit="  ·  金额单位元" if "¥" in t.formats else ""
        put(ws["A2"],("模拟数据  ·  " if trial else "")+f"{period}  ·  {len(t.rows)} 行"+unit)
        ws["A2"].font=Font(name="微软雅黑",color="456375",size=10)
        for j,label in enumerate(t.columns,1):
            h=ws.cell(3,j);put(h,label);h.fill=teal;h.font=head
            h.alignment=Alignment(vertical="center")
            w=max([width(label)+5,14]+[min(width(r[j-1])+3,48) for r in t.rows[:250]])
            ws.column_dimensions[get_column_letter(j)].width=max(w,30 if j==1 and len(t.columns)<=3 else 14)
        for i,row in enumerate(t.rows,4):
            maxlines=1
            for j,(fmt,val) in enumerate(zip(t.formats,row),1):
                c=ws.cell(i,j);put(c,val)
                if i%2==0:c.fill=band
                if fmt in FORMATS:c.number_format=FORMATS[fmt] if fmt!='#' or val is not None and val!=int(val) else "#,##0"
                elif isinstance(val,str):
                    c.alignment=Alignment(wrap_text=True,vertical="center")
                    maxlines=max(maxlines,min(15,val.count("\n")+1+width(val)//int(ws.column_dimensions[get_column_letter(j)].width)))
            ws.row_dimensions[i].height=maxlines*17+5
        ws.auto_filter.ref="A3:"+end+str(3+len(t.rows))
        ws.print_title_rows="1:3";ws.sheet_properties.pageSetUpPr.fitToPage=True
        ws.page_setup.orientation="landscape";ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
        ws.page_margins=PageMargins(left=.3,right=.3,top=.45,bottom=.45)
        preset=PRESETS.get(t.key)
        if chart and (len(tables)==1 or t is tables[0] and t.key=="accio_analysis"):preset=(chart["kind"],chart["x"],chart["y"])
        if preset and t.rows and len(t.rows)<=120 and all(k in t.columns for k in preset[1:]):
            kind,x,y=preset;ix=t.columns.index(x)+1;iy=t.columns.index(y)+1
            if any(r[iy-1]!=None for r in t.rows):
                graph=CHARTS[kind]();graph.title=chart["title"] if chart else y
                if kind=="bar":graph.type="col"
                graph.style=10;graph.height=8.3;graph.width=16
                graph.add_data(Reference(ws,min_col=iy,min_row=3,max_row=3+len(t.rows)),titles_from_data=True)
                graph.set_categories(Reference(ws,min_col=ix,min_row=4,max_row=3+len(t.rows)))
                if kind!="pie":
                    graph.legend=None
                    graph.series[0].graphicalProperties.solidFill="087E74"
                    graph.series[0].graphicalProperties.line.solidFill="087E74"
                ws.add_chart(graph,"A"+str(len(t.rows)+6))
    if type(focus) is int and 0<focus<len(tables):
        book.active=focus
        book.active.sheet_view.tabSelected=True
    buf=BytesIO();book.save(buf);return buf.getvalue()
