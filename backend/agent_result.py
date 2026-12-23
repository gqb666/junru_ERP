"""A compact view of completed, authorized MCP responses when model formatting fails.

No natural-language routing, SQL or additional tool calls. Render only the same
masked facts released to the model for this turn; the usual reference checks
also apply when this is saved or reopened.
"""
from decimal import Decimal
import re
from agent.merchant import PLAN_TOOLS


def _amount(value):
    return f"{Decimal(value):,.2f}".removesuffix(".00")+" 元"


def _period(d):
    if d.get("start") and d.get("end"):
        if d["start"]==d["end"]:return d["start"]
        return d["start"]+" 至 "+d["end"]
    return d.get("as_of") or d.get("posted_on") or d.get("month") or ""


def _order_summary(data):
    total=data["total"]
    entry=data.get("date_basis")=="entered"
    operator=data.get("entry_scope")=="operator"
    states=[(name,data[key]) for name,key in (("已审核","approved_count"),("待审核","pending_count"),("已退回","rejected_count")) if data[key]]
    status="，".join(f"{name} {count} 笔" for name,count in states)
    if len(states)==1:status=("均" if total>1 else "")+states[0][0]
    if entry:
        scope="本人实际录入" if operator else "首次录单"
        if not total:return f'{scope} **0 笔**。'
        out=[f'{scope} **{total} 笔**，合计 **{_amount(data["entry_amount"])}**，{status}。']
        if not operator:
            count=f'销售本人录入 {data["self_entered_count"]} 笔，他人代录 {data["delegated_count"]} 笔'
            if data.get("unknown_operator_count"):count+=f'，录入人未知 {data["unknown_operator_count"]} 笔'
            out.append(count+"。")
    else:
        out=[f'按签约日共 **{total} 笔订单**，已审签约金额 **{_amount(data["signed_amount"])}**。']
        if status:out.append(status+"。")
    items=data.get("items",[])
    if items:
        head=["单号","客户","签约日","金额","状态"]
        if entry:head=["录入时间",*head,"归属销售" if operator else "录入方式"]
        rows=[head,["---"]*len(head)]
        for row in items:
            cells=[row.get("external_no") or "—",row.get("customer_name") or "—",row["signed_on"],
                   _amount(row["signed_amount"]),row["status"]]
            if entry:
                stamp=row["entry_time"][:5]
                if data["start"]!=data["end"]:stamp=row["entered_on"]+" "+stamp
                cells=[stamp,*cells,row["seller"] if operator else row["entry_type"]]
            rows.append(cells)
        out.append("\n".join("| "+" | ".join(r)+" |" for r in rows))
        if len(items)<total:out.append(f'本页显示 {len(items)} 笔。')
    return "\n\n".join(out)


def _data_table(data):
    """Render the returned page without inventing an explanation for missing model prose."""
    from .agent_evidence import escape
    def fmt(value,kind):
        if value is None:return "—"
        if type(value) in (int,float):
            if kind=="¥":return _amount(str(value))
            if kind=="%":return f"{value*100:.2f}%"
            return f"{value:,}"
        return escape(str(value)[:200])
    total=data["total"]
    rows=data["rows"]
    title=" · ".join(escape(x) for x in [data.get("title"),data.get("store"),data.get("window")] if x)
    lines=[f"**{title}**"] if title else []
    if not rows:
        return "\n\n".join(lines+[data.get("note") or "当前范围未返回匹配记录。" if not total else "本页没有更多记录。"])
    if data.get("summary"):
        lines.append("　".join(escape(m["label"])+" "+fmt(m["value"],m["format"]) for m in data["summary"][:6]))
    columns=data["columns"]
    formats=data.get("formats") or ["s"]*len(columns)
    main=["店铺","计划名称","商品标题","关键词","解决方案","日期","消耗","展现","点击","询盘","询盘成本","取数状态"]
    if data.get("action")=="ad_solution_detail":main=["工具","方案ID","核对日期","消耗","点击次数","点击成本","询盘量","询盘转化率","询盘成本"]
    if data.get("action")=="inquiry_compare":main=["店铺","已核买家","平台询盘数","对话买家","CRM 买家","取数状态"]
    if data.get("action")=="inquiry_details":main=["旺旺账号","买家","首条消息","末条消息","买家消息","店铺回复","商品卡片ID","来源"]
    if data.get("action")=="inquiry_messages":main=["旺旺账号","时间","发言方","发言人","原文"]
    chosen=[columns.index(k) for k in main if k in columns]
    if len(chosen)<4:chosen=list(range(min(len(columns),7)))
    chosen=chosen[:9]
    def line(values):return "| "+" | ".join(values)+" |"
    table=[line(escape(columns[i]) for i in chosen),line(["---"]*len(chosen))]
    for row in rows[:6]:
        def cell(i):
            if columns[i]=="原文":return escape(row[i])
            if columns[i]=="旺旺账号" and isinstance(row[i],str) and not re.search(r"[\x60|]",row[i]):
                return "`"+row[i]+"`"
            return fmt(row[i],formats[i])
        table.append(line(cell(i) for i in chosen))
    lines.append("\n".join(table))
    if total>min(len(rows),6):lines.append(f"这里展示 {min(len(rows),6)} 行，共 {total} 行。")
    if data.get("note"):lines.append(escape(data["note"]))
    return "\n\n".join(lines)

def _content(name,d):
    if name in ("batch_shop_data","read_saved_table"):return d["summary"]
    if d.get("created"):return d.get("summary","")+"文件已生成，可在下方下载。"
    if "columns" in d and "rows" in d and "total" in d:return _data_table(d)
    if name=="run_python":return "云端计算完成。"
    if name=="list_orders":return _order_summary(d)
    if name in ("cash_summary","list_payments"):
        return f'按到账日共 {d["total"]} 笔流水，净回款 **{_amount(d["net_received"])}**，其中退款 {_amount(d["refunds"])}。'
    if name=="sales_summary":
        return f'已审 {d["approved_orders"]} 笔，净销售额 **{_amount(d["net_sales"])}**。'
    if name=="receivables":
        return f'含往期共 {d["total"]} 笔未结清，未收 **{_amount(d["receivable"])}**。'
    if name in ("inquiry_summary","list_inquiries"):
        return f'共 {d["inquiries"]} 条询盘，有效 {d["effective"]} 条，重复 {d["duplicates"]} 条。'
    if name in ("list_deals","deal_queue"):
        return f'已审合同 {d["total"]} 笔，待核对 {d["pending"]} 笔。'
    if name=="get_order":
        return f'{d["external_no"]} · {d["signed_on"]} 签约 · {_amount(d["signed_amount"])} · {d["status"]}'
    if name=="get_payment":
        return f'{d["number"]} · {d["kind"]} · {_amount(d["amount"])}'
    return ""


def render(records,max_chars=None,*,partial=False,english=False):
    blocks=[]
    for record in records:
        result=record["result"]
        if not result.get("success"):
            if partial or record.get("repairable"):continue
            return ""
        name=record["tool"]
        if name in ("find_subjects","search_customers"):continue
        d=result["data"]
        text=_content(name,d)
        if not text and partial:continue
        if not text:return ""
        label=" · ".join(x for x in (record.get("subject"),_period(d),record.get("filter_label")) if x)
        blocks.append(("**"+label+"**\n\n" if label else "")+text)
    if not blocks or not partial and not records[-1]["result"].get("success"):return ""
    note="\n\n> MCP 查询结果 · 模型未生成文字总结"
    if english:note="\n\n> Verified results. No model summary was generated."
    if partial:note=""
    # Keep whole tables intact. The complete list of successful calls and
    # sources remains available even if a provider cannot summarize a long run.
    if max_chars and sum(len(b)+2 for b in blocks)+len(note)-2>max_chars:
        size=0
        shown=0
        for b in blocks:
            if size+len(b)+100>max_chars:break
            size+=len(b)+2
            shown+=1
        if not shown:return ""
        note=f"\n\n> 此处列出前 {shown} 项，共 {len(blocks)} 项。其余查询请展开执行记录和来源核对。"+note
        blocks=blocks[:shown]
    return "\n\n".join(blocks)+note


def covered_plan(name,args,records):
    """An earlier complete page covers pagination variants of that exact report."""
    if name not in PLAN_TOOLS:return False
    def selectors(values):
        return {k:v for k,v in values.items() if k not in ("limit","offset")}
    for rec in records:
        if name!=rec["tool"] or not rec["result"]["success"]:continue
        data=rec["result"]["data"]
        if (not data.get("offset") and not data.get("more") and len(data.get("rows",[]))==data.get("total")
                and selectors(args)==selectors(rec["resolved"])):
            return True
    return False


def covered_status(name,args,records):
    """A prior all-status page may prove the answer without a second SQL read."""
    if name!="list_orders" or not args.get("status") or args.get("offset") or args.get("group_by"):
        return False
    def scope(values):
        effective={"date_basis":"signed",**values}
        if effective["date_basis"]=="entered":effective.setdefault("entry_scope","owner")
        return {k:v for k,v in effective.items() if k not in ("limit","offset","status")}
    for rec in records:
        if rec["tool"]!=name or not rec["result"].get("success"):continue
        prev=rec["resolved"]
        if prev.get("status") or prev.get("offset") or scope(prev)!=scope(args):continue
        data=rec["result"]["data"]
        count={"待审核":"pending_count","已审核":"approved_count","已退回":"rejected_count"}.get(args["status"])
        if count and (data[count]==0 or data["total"]==len(data.get("items",[]))):return True
    return False


def execution(records, english=False):
    """Expose real ranges and execution counts instead of concatenating every preview."""
    grouped={}
    for rec in records:
        result=rec["result"]
        data=result.get("data",{})
        key=(rec.get("title") or rec["tool"], data.get("store") or rec.get("resolved",{}).get("store") or "")
        row=grouped.setdefault(key,dict(ok=0,fail=0,days=set()))
        row["ok" if result.get("success") else "fail"]+=1
        if result.get("success"):
            if stamp:=rec.get("resolved",{}).get("date"):row["days"].add(stamp)
    lines=[]
    for (title,store),item in grouped.items():
        details=[f'{item["ok"]} completed' if english else f'返回 {item["ok"]} 次']
        if item["days"]:
            days=len(item["days"])
            details.append(f"{days} dates" if english else f"涉及 {days} 个日期")
        if item["fail"]:
            details.append(f'{item["fail"]} failed' if english else f'{item["fail"]} 次失败')
        lines.append("- "+" · ".join(filter(None,(title,store,*details))))
    lines.append("\nOpen each step to check the actual results. No final calculation was confirmed." if english
                 else "\n点开执行记录中的各项可核对参数和结果。尚未核实最终计算结果。")
    return "\n".join(lines)
