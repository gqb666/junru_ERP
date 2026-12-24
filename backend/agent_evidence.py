
"""Minimal model evidence and clickable sources are different representations."""
from __future__ import annotations
import json,re
from agent.merchant import PLAN_REPORTS
from .ai_access import TOOL_NAMES
from agent.extended_schemas import REPORTS,FILES,SHOP,NATIVE,COMMERCE,WEB

ROUTES={
    "list_orders":"sales","get_order":"sales","sales_summary":"sales","receivables":"sales",
    "list_payments":"cash","cash_summary":"cash","get_payment":"cash",
    "inquiry_summary":"inquiries","list_inquiries":"inquiries","list_deals":"deals","deal_queue":"deals",
    "customer_followups":"clients","search_customers":"clients","find_subjects":"clients"
}

# Whitelist the values a model may need for a business answer. Never forward raw
# data, contacts, free text, internal identifiers, keys, full logs or prior tool messages.
SAFE=frozenset("""
month start end as_of total group_by group_total approved_count pending_count rejected_count
approved_orders pending_orders rejected_orders net_sales adjustments allocated_cash signed_month_collected
receivable_end sales_target cash_budget sales_completion cash_completion signed_amount net_amount gross_amount
discount period_collected collected_to_date receivable overpaid received refunds net_received allocated
unassigned inquiries effective duplicates pending invalid converted verified choices first repeat customers
scoped approved status payment_status kind date posted_on signed_on amount acquired_on stage bucket
last_follow_on next_on review category product_type products lead_on won_on needs_choice matched assigned
partial_payments has_payment_access sales target exact
date_basis entry_scope entered_on entry_time entry_type entry_amount self_entered_count delegated_count unknown_operator_count
""".split())
IDENTITY={"external_no":"合同","customer_name":"客户","display_name":"客户","seller":"销售","team":"分组",
          "payer":"付款方","number":"流水","account":"账号","store":"店铺","name":"人员","detail":"信息"}
KEYS={"order":"order","customer":"client","seller":"seller"}
SUBJECTS={"order":"合同","customer":"客户","seller":"销售"}


def escape(text):
    return re.sub(r'([\\|*_<>\[\]\x60~])',r'\\\1'," ".join(str(text).split()))


class Evidence:
    def __init__(self,old=None):
        self.values=dict(old or {})
        self.index={(v["type"],v["label"],v.get("key")):k for k,v in self.values.items()}
        self.buffer=""
        self.refs=set()
        self.sources=[]
        self.used=set()
        self.rows=[]
        # Only metadata from this turn's authorized store results.
        self.store_windows=set()
        self.store_formats={}

    def tag(self,kind,label,record_id=None):
        if not label:return None
        label=str(label)[:240]
        key=(kind,label,record_id)
        if key not in self.index:
            i=1
            while f"【{kind}{i}】" in self.values:i+=1
            token=f"【{kind}{i}】"
            self.index[key]=token
            self.values[token]=dict(type=kind,label=label,key=record_id)
        token=self.index[key]
        self.used.add(token)
        return token

    def visible(self,chunk,final=False):
        # Aliases can straddle UTF-8 and SSE chunk boundaries.
        text=self.buffer+chunk
        self.buffer=""
        if not final and text.rfind("【")>text.rfind("】"):
            pos=text.rfind("【")
            if len(text)-pos<36:
                self.buffer=text[pos:]
                text=text[:pos]
        def public(m):
            token=m[0]
            if token not in self.values:return token
            self.used.add(token)
            return escape(self.values[token]["label"])
        return re.sub(r"【[^】\n]{1,35}】",public,text)

    def render(self,obj,group=""):
        result={}
        for k,v in obj.items():
            if k in ("items","groups","people","products","splits","payments"):
                if isinstance(v,list):
                    result[k]=[self.render(i,group) if isinstance(i,dict) else i for i in v[:10]]
                    if len(v)>10:result[k+"_truncated"]=True
            elif k=="label":
                if group in ("day","month","channel","product","category","status","payment_status"):
                    result[k]=v
                elif not group and obj.get("kind") in SUBJECTS and obj.get("id"):
                    # A directory result must be reversible only on the server. Two
                    # people with the same display name must get distinct aliases.
                    result[k]=self.tag(SUBJECTS[obj["kind"]],v,obj["id"])
                else:result[k]=self.tag({"seller":"销售","customer":"客户","team":"分组","store":"店铺","payer":"付款方"}.get(group,SUBJECTS.get(obj.get("kind"),"对象")),v)
            elif k in IDENTITY:
                link={"external_no":"order_id","number":"payment_id","display_name":"customer_id","customer_name":"customer_id"}.get(k)
                result[k]=self.tag(IDENTITY[k],v,obj.get(link) if link else None)
            elif k=="channel":
                from .core import ORDER_CHANNELS
                result[k]=v if v in ORDER_CHANNELS else self.tag("渠道",v)
            elif k in SAFE and not isinstance(v,(list,dict)):result[k]=v
        return result

    def store_facts(self,data):
        # Keep actual rows intact. Never cut JSON, average rates, or turn page counts into totals.
        plans=data.get("action") in PLAN_REPORTS
        rows=data["rows"][:50 if plans or data.get("action")=="inquiry_messages" else 10]
        if not plans:
            while len(rows)>1 and len(json.dumps(rows,ensure_ascii=False))>7500:rows=rows[:-1]
        fact=data|dict(rows=rows,more=data.get("more",False) or len(rows)<len(data["rows"]),
                       source="1688 店铺实查",shown=len(rows))
        if fact["more"]:fact["next_offset"]=data.get("offset",0)+len(rows)
        return fact

    def record(self,tool,args,data,base):
        date=data.get("as_of") or data.get("end") or data.get("posted_on") or args.get("month") or base
        if tool in ("load_skill","search_skills"):
            self.sources.append(dict(title=TOOL_NAMES[tool],tool=tool,month=date[:7],route="skills"))
            return data
        if tool in NATIVE:
            self.sources.append(dict(title=data["name"],file_id=data["file_id"],file_kind=data["kind"],tool=tool,month=(args.get("date") or date)[:7]))
            return dict(created=True,kind=data["kind"],size=data["size"],summary=data["summary"])
        if tool in FILES:
            if tool=="read_file":
                return {"text":data["text"],"total":data["total"],"more":data["more"],"offset":data["offset"]}
            self.sources.append(dict(title=data["name"],file_id=data["file_id"],file_kind=data["kind"],tool=tool,month=date[:7]))
            receipt=dict(created=True,kind=data["kind"],size=data["size"])
            if tool=="create_workbook":
                receipt["layout"]=data.get("summary","普通明细表，同一工作表逐行展示，未合并数据单元格。")
            return receipt
        if tool=="run_python":
            self.sources.append(dict(title="云端计算",tool=tool,month=date[:7],route="files"))
            return dict(stdout=data["stdout"][:6000],truncated=len(data["stdout"])>6000)
        if tool in COMMERCE:
            self.sources.append(dict(title=TOOL_NAMES[tool],tool=tool,month=date[:7],route="stores" if tool=="read_accio_tool" else "agents"))
            if tool=="search_accio_tools":
                return {**data,"items":[dict(name=t["name"],description=t["description"][:110],mode=t["mode"]) for t in data["items"][:12]]}
            if tool=="describe_accio_tool":return {**data,"schema_json":data["schema_json"][:5500]}
            if tool=="read_accio_tool":
                payload=json.loads(data["report_json"])
                if "rows" in payload:return self.store_facts(payload)
                return data
            return data
        if tool in WEB:
            rows=data.get("results",[]) if tool=="web_search" else [data]
            for row in rows[:20]:
                if isinstance(row,dict) and row.get("url"):
                    if not any(source.get("url") == row["url"] for source in self.sources):
                        self.sources.append(dict(title=str(row.get("title") or row["url"])[:120],
                                                 url=row["url"], tool=tool, route="web", month="",
                                                 published_at=row.get("published_at", "")[:64],
                                                 excerpt=str(row.get("snippet") or row.get("text") or "")[:300],
                                                 provider=row.get("source", "")))
            return data
        if tool in SHOP:
            if data.get("rows"):
                if data.get("window"):self.store_windows.add(data["window"])
                for column,fmt in zip(data.get("columns",[]),data.get("formats",[])):
                    if fmt in ("¥","%"):self.store_formats[column]=fmt
            source=dict(title=TOOL_NAMES[tool],tool=tool,month=date[:7],route="stores")
            if tool in ("shop_1688_inquiry_compare","shop_1688_inquiry_details"):
                store=data["store"] if tool.endswith("_details") or len(args.get("stores",[]))==1 else ""
                source.update(title=(store+" 询盘明细") if store else "各店询盘人数",period=data["window"],
                              month=data["window"][:7],tab="inquiry:"+data["window"]+":"+store)
                source["stores"]=[store] if store else [r[0] for r in data["rows"]]
                if data["action"]=="inquiry_messages":
                    source["title"]=store+" 聊天记录"
                    if args.get("buyer_id"):source["buyer"]=args["buyer_id"]
            self.sources.append(source)
            if tool=="list_1688_stores":return data
            if "rows" in data:
                facts=self.store_facts(data)
                if tool=="shop_1688_inquiry_details" and data["columns"][0]=="旺旺账号":
                    source["buyers"]=list(dict.fromkeys(row[0] for row in facts["rows"]))
                return facts
            return data|dict(source="1688 店铺实查")
        if tool in REPORTS:
            from .grids import private_role
            route=REPORTS[tool][2]
            self.sources.append(dict(title=TOOL_NAMES[tool],tool=tool,month=date[:7],route=route))
            rows=[]
            for row in data["rows"][:10]:
                values=[]
                for col,x in zip(data["columns"],row):
                    kind=private_role(col)
                    if kind and x:values.append(self.tag(kind,x) if kind!="省略" else None)
                    else:values.append(x)
                rows.append(values)
            return {**data,"rows":rows}
        route=ROUTES[tool]
        def register(kind,key,label,dt):
            if not key:return
            self.refs.add(("order" if kind=="deal" else kind,key))
            if kind=="seller" or len(self.sources)>=24:return
            if any(i.get("kind")==kind and i.get("id")==key for i in self.sources):return
            destination={"order":"sales","receipt":"cash","inquiry":"inquiries","deal":"deals","client":"clients"}[kind]
            self.sources.append(dict(kind=kind,id=key,tool=tool,route=destination,
                                month=(dt or date)[:7],title=(label or TOOL_NAMES[tool])[:65]))
        before=len(self.sources)
        for row in [data,*data.get("items",[])]:
            if "order_id" in row:
                register("deal" if route=="deals" else "order",row["order_id"],row.get("external_no"),row.get("signed_on"))
            if "payment_id" in row:register("receipt",row["payment_id"],row.get("number"),row.get("posted_on"))
            if "inquiry_id" in row:register("inquiry",row["inquiry_id"],row.get("account"),row.get("date"))
            if route=="clients" and "customer_id" in row:register("client",row["customer_id"],row.get("display_name"),None)
            if tool=="find_subjects" and "id" in row:register(KEYS[row["kind"]],row["id"],row["label"],None)
            for split in row.get("splits",[]):self.refs.add(("order",split["order_id"]))
            for p in row.get("payments",[]):register("receipt",p.get("payment_id"),p.get("number"),p.get("posted_on"))
        if tool!="find_subjects" and before==len(self.sources) and not any(i["tool"]==tool and i["month"]==date[:7] for i in self.sources):
            ref=dict(title="首次录单" if args.get("date_basis")=="entered" else TOOL_NAMES[tool],tool=tool,month=date[:7])
            if args.get("start") and args.get("end"):
                start,end=args["start"],args["end"]
                if start==end:ref["period"]=start
                elif start.endswith("-01-01") and end==start[:4]+"-12-31":
                    ref["period"]=start[:4]+" 年全年"
                else:ref["period"]=start+" 至 "+end
            if set(args)<={"month","limit","offset","by_person"}:ref["route"]=route
            if tool=="sales_summary" and args.get("by_person"):ref["tab"]="manager"
            if route=="deals":ref["tab"]="contracts"
            self.sources.append(ref)
        fact=self.render(data,data.get("group_by",""))
        # Preserve displayed row order for a natural “第二笔呢” follow-up. Only
        # placeholders are sent to the model. IDs stay in the encrypted store.
        for record in fact.get("items",[]):
            token=record.get("external_no") or record.get("number") or record.get("display_name")
            if token and token not in self.rows and len(self.rows)<20:self.rows.append(token)
        return fact

    def candidates(self,choices):
        items=[]
        for i,row in enumerate(choices,1):
            self.refs.add((KEYS[row["kind"]],row["id"]))
            items.append(dict(candidate=i,kind=SUBJECTS[row["kind"]],
               detail=self.tag("候选",row["detail"]+" · "+row["id"][-6:])))
        return items
