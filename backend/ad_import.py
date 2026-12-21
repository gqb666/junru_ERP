"""Preview the WPS ad-monitor worksheets or our own exported ad table.
Never evaluate a formula or silently assign a row to another month.
"""
from datetime import date,datetime
from io import BytesIO
import re
from zipfile import ZipFile
from openpyxl import load_workbook
from . import operations
from .core import Rule,need,norm,period,require,txt,money

def span(raw,month):
    if isinstance(raw,(date,datetime)):raw=raw.isoformat()[:10]
    s=norm(raw).replace(" ","").replace("月",".").replace("日","").replace("年",".").replace("/",".")
    s=re.sub("[—–至~～]","-",s)
    if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}",s):s=s.replace("-",".")
    parts=s.split("-")
    need(1<=len(parts)<=2,"日期格式无法识别")
    points=[]
    for part in parts:
        seq=part.split(".")
        need(len(seq)<=3 and all(x.isdecimal() and len(x)<=4 for x in seq),"日期格式无法识别")
        vals=list(map(int,seq))
        if len(vals)==1:vals=[int(month[5:]),*vals]
        if len(vals)==2:vals=[int(month[:4]),*vals]
        try:v=date(*vals).isoformat()
        except ValueError:raise Rule("请检查日期") from None
        need(v[:7]==month,"日期属于其他月份，请核对模板")
        points.append(v)
    return points[0],points[-1]

def integer(value):
    v=norm(value if value!=0 else "0").replace(",","")
    need(re.fullmatch(r"[0-9]{1,10}(?:\.0+)?",v),"点击或询盘量不是有效的整数")
    return int(v.split(".")[0])

def inspect(s,u,data,month,store,sheet=""):
    require(u,"edit_ads");period(month);store=operations.store_name(store)
    need(0<len(data)<=5242880,"请选择不超过 5 MB 的 xlsx 工作簿")
    try:
        with ZipFile(BytesIO(data)) as f:
            need(len(f.infolist())<=500 and sum(x.file_size for x in f.infolist())<=32*1024*1024,"工作簿过大，请分表导入")
            need(not any("vbaproject" in n.lower() or "externallinks/" in n.lower() for n in f.namelist()),"请先移除宏和外部链接")
        wb=load_workbook(BytesIO(data),read_only=True,data_only=False,keep_links=False)
        try:
            names=[w.title for w in wb if w.sheet_state=="visible" and not re.search(r"停[\s)）】\]]*$",w.title)]
            need(names,"没有可导入的在用工作表")
            if not sheet:
                hits=[name for name in names if re.search(r"(?<!\d)0?"+str(int(month[-2:]))+r"月",name)]
                if len(names)==1:sheet=names[0]
                elif len(hits)==1:sheet=hits[0]
                elif "广告监测表" in names:sheet="广告监测表"
                else:return dict(sheet="",sheets=names,rows=[],warnings=[],skipped=0)
            need(sheet in names,"请选择在用的工作表")
            ws=wb[sheet]
            need((ws.max_row or 0)<=2000,"请将工作表拆分至 2000 行以内")
            rows=ws.iter_rows(max_col=18,max_row=min(2000,ws.max_row or 2000),values_only=True)
            existing=operations.entries(s,u,month,month,conflicts=True)
            accepted=[];warnings=[];ignored=0;columns={};raw=None
            for index,row in enumerate(rows,1):
                if not columns:
                    words=[norm(x) for x in row]
                    if index<=12 and ("投放工具" in words or "工具" in words) and ("消耗" in words or "广告消耗" in words):
                        def find(*choices):
                            return next((words.index(k) for k in choices if k in words),-1)
                        columns=dict(start=find("开始日期","日期"),end=find("结束日期"),store=find("投放来源","店铺"),tool=find("投放工具","工具"),
                                     spend=find("消耗","广告消耗"),clicks=find("点击次数","点击量"),leads=find("广告询盘量","询盘量"))
                        need(all(columns[k]>=0 for k in ("start","tool","spend","clicks","leads")),"缺少日期、工具、消耗、点击次数或询盘量")
                    continue
                def col(k):return row[columns[k]] if columns[k]>=0 else None
                if col("start") is not None and norm(col("start")):raw=col("start")
                tool=norm(col("tool"))
                if tool in ("总计","合计","小计","本周合计","工具","投放工具") or not any(col(k)!=None and str(col(k)).strip() for k in ("spend","clicks","leads")):
                    ignored+=1;continue
                try:
                    start,end=span(raw,month)
                    if col("end"):end=span(col("end"),month)[1]
                    source=norm(col("store")) if col("store") else store
                    need(tool and not tool.startswith(("=","#")),"请核对工具名称")
                    need(all(col(k) is not None and not str(col(k)).startswith(("=","#")) for k in ("spend","clicks","leads")),
                         "原始数值缺失或是公式，请核对实际值")
                    item=dict(kind="ad",start=start,end=end,store=source,tool=tool,spend=str(col("spend")).strip(),
                              clicks=integer(col("clicks")),leads=integer(col("leads")))
                    checked=operations.clean(item)
                    need(operations.matches(checked["store"],store),"店铺不符")
                    operations.check_overlap(checked,existing)
                    existing.append(checked)
                    accepted.append({"row":index,"record":item|dict(store=checked["store"],tool=checked["tool"],spend=money(checked["spend"]))})
                except Rule as e:warnings.append(dict(row=index,reason=e.message))
            need(columns,"未识别出广告监测表头，请使用原表或本系统导出的投放明细")
            need(len(accepted)<=400,"每批最多 400 条投放，请拆分后导入")
            return dict(sheet=sheet,sheets=names,rows=accepted,warnings=warnings,skipped=ignored)
        finally:wb.close()
    except Rule:raise
    except Exception:raise Rule("无法读取工作簿，请检查文件格式和日期") from None
