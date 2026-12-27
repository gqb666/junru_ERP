"""Public action notes from resolved tools and verified aggregates only."""
from decimal import Decimal
import re
from agent.extended_schemas import REPORTS
from agent.merchant import SPECS,PLAN_TOOLS
from .ai_access import TOOL_NAMES

# These describe what a call checks. Never interpolate user text, model analysis,
# connector messages, buyer identifiers or individual business records here.
PURPOSES={
    "find_subjects":"先确认查询对象，避免把同名的记录算在一起。",
    "search_customers":"核对匹配的客户档案，区分同名客户。",
    "customer_followups":"按时间核对客户最近的跟进情况。",
    "list_orders":"按签订日期核对订单，分开看已审和待审记录。",
    "get_order":"核对合同签订金额、调整和已分配的回款。",
    "sales_summary":"按签订月统计已审合同，调整按生效月计入。",
    "receivables":"核对合同净额和已收款，找出尚未收清的合同。",
    "list_payments":"按实际流水日期核对收款和退款。",
    "cash_summary":"从实际到账中扣除退款，核对净回款。",
    "get_payment":"核对这笔流水分配到了哪些合同。",
    "list_inquiries":"逐条核对询盘，区分有效、重复和待核记录。",
    "inquiry_summary":"把有效首询与重复、待核、无效记录分开统计。",
    "list_deals":"核对成交记录与历史询盘的匹配情况。",
    "deal_queue":"找出尚未确认询盘来源的成交记录。",
    "list_1688_stores":"确认当前能查询哪些店铺。",
    "list_files":"定位当前账号可用的文件。",
    "read_file":"读取所选文件，核对本次需要的内容。",
    "download_file":"按顺序读取文件分段。",
    "write_file":"将整理好的内容保存到我的文件。",
    "create_workbook":"把已整理的明细和指标写入 Excel。",
    "draw_chart":"用本次选定的指标绘图，方便对比。",
    "run_python":"按本次任务的计算步骤处理数据。",
    "run_skill_script":"运行已注册技能脚本，取得本次任务的实际结果。",
    "web_search":"搜索公开网页，获取可核对的外部资料。",
    "web_fetch":"读取指定公开网页，提取正文供核对。",
    "load_skill":"确认这项业务的统计口径和操作流程。",
    "search_skills":"查找适用于当前问题的业务指南。",
    "accio_workbook_check":"核对工作簿的结构和数据。",
    "accio_ad_monitor":"整理各项投放指标，生成广告监测表。",
    "accio_inquiry_check":"按日核对店铺询盘记录。",
    "accio_inquiry_files":"对照两份询盘记录，核对差异。",
    "search_accio_tools":"查找能获取所需指标的店铺工具。",
    "describe_accio_tool":"核对店铺查询支持的条件和必填项。",
    "read_accio_tool":"按授权范围读取本次需要的店铺指标。",
    "request_accio_action":"整理拟执行的操作，等待授权确认。",
    "get_accio_action":"查看操作是否已确认和执行。",
}

SHOP_PURPOSES={
    "ad_compare":"比较各店获得一条广告询盘要花多少钱。",
    "ad_matrix":"按计划核对各店的花费和询盘。",
    "ad_plans":"按计划对照花费和询盘，核对投放效率。",
    "ad_solutions":"按推广方案核对点击和询盘转化。",
    "ad_records":"逐日核对每个预算档位的实际投放。",
    "ad_trend":"按天对照花费和询盘，看两者是否同步变化。",
    "ad_items":"按商品核对广告花费和带来的询盘。",
    "ad_keywords":"对照点击与询盘，查看付费词的转化表现。",
    "ad_audience":"分人群查看投放效果，避免把重叠人群相加。",
    "ad_regions":"对比不同地区的广告花费和转化。",
    "source_compare":"对照各店的访客来源，确认流量主要从哪里来。",
    "channel_compare":"按同一天的数据对照各店搜索和广告流量。",
    "traffic":"查看各个入口带来的访客和占比。",
    "traffic_keywords":"按进店搜索词核对访客量。",
    "traffic_overview":"对照前一天和同期的访客量与浏览量。",
    "traffic_trend":"按天查看访客变化，定位波动日期。",
    "channel_traffic":"对照搜索访客和广告访客，核对引流表现。",
    "inquiry_compare":"分开核对平台询盘条数和各店去重后的买家人数。",
    "inquiry_details":"对照当天对话和 CRM，核对买家记录的来源。",
    "product_search":"按关键词匹配店内商品，确认商品范围。",
    "items":"按商品对照展现、访客和支付表现。",
    "price":"按规格核对商品的当前报价。",
    "stock":"按规格核对在售数量和库存。",
    "metrics":"对照店铺和同行的指标，查看同期变化。",
}


def purpose(name,args):
    if name=="list_orders" and args.get("date_basis")=="entered":
        return "按实际录入日期核对登记的订单和金额。"
    if name=="batch_shop_data":
        if args.get("source"):return "沿用本会话已核数据，只补缺少的字段。"
        return "按店铺和日期范围批量取数，核对来源覆盖情况。"
    if name in PURPOSES:return PURPOSES[name]
    if name in REPORTS:return f"按当前筛选条件核对{REPORTS[name][3]}。"
    if not name.startswith("shop_1688_"):return ""
    key=name.removeprefix("shop_1688_")
    if key=="inquiry_details" and (args.get("view")=="messages" or "buyer_id" in args):
        offset=args.get("offset",0)
        if type(offset) is int and offset>0:return f"从第 {offset+1} 段继续核对双方的发言。"
        return "按时间核对买家发言和店铺回复，查看接待情况。"
    if key in ("ad_plans","ad_records") and args.get("solution_id"):
        return "按方案编号逐日对照花费和点击，分开同名投放记录。"
    if key=="ad_waste":
        unit={"plan":"计划","item":"商品","keyword":"付费词"}.get(args.get("dimension"),"计划")
        return f"筛出有花费且询盘明确为零的{unit}。"
    if key in SHOP_PURPOSES:return SHOP_PURPOSES[key]
    if key in SPECS:return f"核对{SPECS[key].title}，查看店铺实际返回的数据。"
    return ""


def english(question):
    return bool(re.search("[A-Za-z]",question) and not re.search(r"[\u3400-\u9fff]",question))


def received(attachments,en):
    """No promise that a file has been read before a tool or model responds."""
    if not attachments:return ""
    images=sum(a["kind"]=="image" for a in attachments)
    docs=len(attachments)-images
    if en:
        parts=[f"{n} {k}"+("s" if n>1 else "") for n,k in [(images,"image"),(docs,"file")] if n]
        return "Received "+" and ".join(parts)+"."
    parts=[f"{n} {k}" for n,k in [(images,"张图片"),(docs,"份文件")] if n]
    return "已收到"+"和".join(parts)+"。"


def public_phrase(text,limit):
    """Allow short, localized public updates, excluding markup, links and identifiers."""
    return (isinstance(text,str) and 0<len(text)<=limit and
            all(c.isalpha() or c in " ，。、；：！？….,!?'-’" for c in text))


def verified(batch,en):
    """Recap only measured counts and approved aggregate notes, never arbitrary tool output."""
    facts=[]
    for item in batch:
        result=item["result"]
        if not result["success"]:continue
        name=item["tool"]
        data=result["data"]
        fact=item["step"].get("finding","") if not en else ""
        if name in PLAN_TOOLS and "rows" in data:
            n=len(data["rows"])
            first=data.get("offset",0)+1
            if en:
                fact=f"Received rows {first}–{first+n-1} of {data['total']}." if n else "No rows on this page."
            else:
                source=SPECS[name.removeprefix("shop_1688_")].title
                store=data.get("store","").removeprefix("1688")
                if store and "、" not in store and name not in ("shop_1688_ad_matrix","shop_1688_ad_compare"):
                    source=store+" · "+source
                size=f"第 {first}–{first+n-1} 条，共 {data['total']} 条" if n and (first>1 or data.get("more")) else f"{n} 条"
                fact=f"{source}返回 {size}。"+fact
        elif name=="search_skills":
            n=data.get("total")
            if type(n) is int:fact=f"Matching guides: {n}." if en else f"匹配到 {n} 项技能。"
        elif name=="load_skill":fact="Guide loaded." if en else "已读取技能说明。"
        elif name in ("create_workbook","draw_chart") and data.get("created"):
            fact="File generated." if en else "文件已生成，可在回复下方下载。"
        if fact and fact not in facts:facts.append(fact)
    if facts:
        # Show each shop in a three-store pass without adding overlapping metrics.
        if len(facts)>2 and len(set(r["tool"] for r in batch))==1 and batch[0]["tool"] in PLAN_TOOLS:
            return (" " if en else "").join(facts[:3])
        return (" " if en else "").join(facts[:2])
    n=sum(bool(r["result"]["success"]) for r in batch)
    if not n:return ""
    return (f"Received {n} tool result"+("s." if n!=1 else ".")) if en else f"已收到 {n} 项工具结果。"


def stage_title(batch,default,en=False):
    """A short, verifiable heading until an optional public model update arrives."""
    if not batch:return "Using previous results" if en else default
    if any(not r["result"]["success"] for r in batch):
        return "Checking missing information" if en else default
    tools={r["tool"] for r in batch}
    pages=[r["result"]["data"] for r in batch]
    if tools=={"delegate_tasks"}:
        missing=any(v.get("completed",0)<len(v.get("assignments",())) for v in pages)
        if en:return "Reviewing outstanding tasks" if missing else "Combining team results"
        return "核对剩余分工" if missing else "汇总协作结果"
    if tools=={"project_command"}:
        observed_ok=pages[-1].get("exit_code")==0 and not pages[-1].get("test_observation")
        if not observed_ok:return "Reviewing the failure" if en else "定位执行失败原因"
        return "Checking test results" if en else "核对测试结果" if pages[-1].get("test") else "核对命令输出"
    if len(tools)==1:
        operation={"project_files":("查看项目内容","Reviewing the project"),"project_edit":("核对代码改动","Checking changes"),
                   "project_export":("核对项目打包结果","Checking the archive"),"execute_script":("检查脚本结果","Checking script output"),
                   "task_plan":("安排下一步","Planning the next step"),"inspect_tables":("确认可用表格","Checking tables"),
                   "remember_preference":("核对个人记忆","Checking preferences"),"prepare_business_draft":("核对录入草稿","Checking the draft")}
        name=next(iter(tools))
        if name in operation:return operation[name][int(en)]
    if tools=={"read_saved_table"}:return "Checking saved rows" if en else "核对已保存的表格明细"
    if tools=={"batch_shop_data"}:
        if en:return "Checking batch results"
        return "核对导出文件" if pages[-1].get("exported") else "检查脚本计算结果" if pages[-1].get("script") else "核对批量取数范围"
    if en:
        if tools=={"search_skills"}:return "Checking available guides"
        if tools=={"load_skill"}:return "Reviewing the guide"
        if tools<={"create_workbook","draw_chart"}:return "Checking generated files"
        if len(pages)==1 and tools<=PLAN_TOOLS:
            return f"Checking {len(pages[0].get('rows',[]))} advertising records"
        return "Reviewing the latest results"
    if tools=={"search_skills"}:
        n=pages[0].get("total") if len(pages)==1 else None
        if n==0:return "未匹配到相关技能"
        if type(n) is int:return f"比对 {n} 项候选技能"
    if default=="整理查询结果":
        # Use known business names only. Neither MCP payloads nor user-supplied
        # tool identifiers are suitable as headings.
        if len(tools)==1:
            name=next(iter(tools))
            if name=="read_file":return "核对附件内容"
            if name=="list_1688_stores":return "确认可用店铺"
            if name not in TOOL_NAMES:
                return "核对外部资料" if len(batch)==1 else f"比对 {len(batch)} 项外部资料"
            n=pages[0].get("total") if len(batch)==1 else None
            amount=f" {n} 条" if type(n) is int and n>0 else ""
            return "核对"+amount+TOOL_NAMES[name]
        return f"交叉核对 {len(batch)} 项资料"
    if not all(t.startswith("shop_1688_") for t in tools):return default
    if "shop_1688_ad_compare" in tools and "shop_1688_source_compare" in tools:
        return "对照投放、流量与询盘" if "shop_1688_inquiry_compare" in tools else "对照投放和流量来源"
    stores={d.get("store","").removeprefix("1688") for d in pages if d.get("store") and "、" not in d["store"]}
    owner=next(iter(stores)) if len(stores)==1 else f" {len(stores)} 家店" if stores else ""
    if tools=={"shop_1688_ad_items","shop_1688_ad_keywords"}:return f"比对{owner}的商品与引流词" if owner else default
    if tools=={"shop_1688_ad_waste"} and owner:return f"排查{owner}的零询盘消耗"
    if tools<=PLAN_TOOLS and len(tools)>1:return "对照投放汇总和各项明细"
    if tools<=PLAN_TOOLS and len(tools)==1:
        action=next(iter(tools)).removeprefix("shop_1688_")
        if any(d.get("action")=="ad_solution_detail" for d in pages):return "核对同名方案的归属"
        label={"ad_matrix":"投放明细","ad_plans":"投放计划","ad_solutions":"推广方案",
               "ad_records":"逐日记录","ad_compare":"店铺广告数据"}[action]
        if action in ("ad_matrix","ad_compare"):owner=""
        subject=owner+"的" if owner else ""
        if len(pages)==1:
            page=pages[0]
            n=len(page.get("rows",[]))
            at=page.get("offset",0)
            if not n:return f"复查{label}的筛选条件"
            if at or page.get("more"):
                span=f"{at+1}–{at+n}" if n>1 else str(at+1)
                return f"核对{subject}第 {span} 条{label}"
            return f"核对{subject} {n} 条{label}"
        if len(stores)==len(pages):return f"比对 {len(stores)} 家店的{label}"
    return default


def review(batch):
    """Name the next public stage using just the preceding batch's tool types and statuses."""
    if not batch:return "整理已有结果","查询范围已经覆盖，直接整理已有结果。"
    failed=sum(not item["result"]["success"] for item in batch)
    if failed:
        if all(item["tool"]=="load_skill" and item.get("repairable") for item in batch if not item["result"]["success"]):
            return "核对技能名称","核对可用的技能，保留已查到的数据。"
        return "核对查询范围",f"本轮有 {failed} 项未完成，正在核对可用信息。"
    tools={item["tool"] for item in batch}
    if tools=={"search_skills"}:return "核对可用技能","检查检索结果与当前需求是否匹配。"
    if tools=={"load_skill"}:return "核对使用方法","对照本次要求，核对适用的步骤。"
    if tools<={"create_workbook","draw_chart"}:return "核对生成文件","整理生成结果和下载入口。"
    if tools & {"find_subjects","search_customers"}:
        return "确认查询范围","核对匹配到的业务对象和查询条件。"
    if "list_orders" in tools and tools & {"list_payments","cash_summary"}:
        return "核对订单与回款","分开整理已签金额和实际到账。"
    shops={n.removeprefix("shop_1688_") for n in tools if n.startswith("shop_1688_")}
    if len(shops)==len(tools):
        if "ad_compare" in shops and shops & {"source_compare","inquiry_compare","channel_compare"}:
            return "对照店铺表现",f"已收到 {len(batch)} 项结果，按店铺分别整理各项指标。"
        if shops=={"ad_items","ad_keywords"}:
            return "整理商品与引流词","分别看商品和付费词的表现，避免重复计算花费。"
        if shops<={"ad_compare","ad_matrix","ad_solutions"} and len(shops)>1:
            return "核对投放汇总","对照汇总与明细，检查统计范围是否一致。"
        if shops<={"ad_plans","ad_matrix","ad_records","ad_waste"}:
            if shops=={"ad_waste"}:return "核对零询盘消耗","只统计有花费且询盘量明确为零的记录。"
            return "核对投放明细","按不同投放记录对照花费与询盘。"
        if shops<={"inquiry_details","inquiry_compare"}:
            return "整理询盘记录","按店铺和日期整理已返回的询盘信息。"
        if len(shops)==1 and (spec:=SPECS.get(next(iter(shops)))):
            return "整理"+spec.title,f"已收到 {len(batch)} 项结果，正在核对统计范围。"
    return "整理查询结果","正在对照本次问题整理返回的信息。"


def number(value):
    # Ledger amounts are decimal strings, shop metrics are JSON numbers.
    if type(value) not in (int,float,str) or not re.fullmatch(r"-?[0-9]{1,18}(?:\.[0-9]{1,8})?",str(value)):
        return None
    return Decimal(str(value))


def column(data,label):
    columns=data.get("columns",[])
    if label not in columns:return []
    pos=columns.index(label)
    return [row[pos] if pos<len(row) else None for row in data.get("rows",[])]


def shop_finding(key,data):
    stats={m["label"]:number(m.get("value")) for m in data.get("summary",[])}
    note=data.get("note","")
    if key=="inquiry_compare":
        if "缺失或不全" in note:return "部分店铺数据未取全，暂不合计买家人数。"
        if (count:=stats.get("店内去重合计")) is not None:return f"各店去重后合计 {count:,} 位买家，未跨店去重。"
        if (count:=stats.get("已核买家")) is not None:return f"本店去重后有 {count:,} 位买家。"
    if key=="inquiry_details":
        if "对话未取全" in note or "对话不全" in note:return "对话未取全，不能据此判断是否漏接。"
        if data.get("action")=="inquiry_messages":
            actors=column(data,"发言方")
            if actors and all(a in ("买家","店铺") for a in actors):return f"本页买家发言 {actors.count('买家')} 段，店铺回复 {actors.count('店铺')} 段。"
            return "" if data.get("rows") else "本页未返回匹配的聊天记录。"
        if "本次取数不完整" in note:return "仅核对到部分买家记录。"
        if (cards:=stats.get("有商品卡片")) is not None:
            return f"有 {cards:,} 位买家的记录包含商品卡片。" if cards else "本次记录中未找到商品卡片。"
    if "有店铺未返回可比数据" in note or "有店铺未返回数据" in note:return "部分店铺缺少可比数据，空缺项未计为零。"
    if key=="source_compare":
        entries=column(data,"主要流量入口")
        if entries and all(entries) and column(data,"取数状态")==["已核对"]*len(entries):
            search=entries.count("搜索")
            if search==len(entries):
                return f"本页 {search} 家店的主要入口都是搜索。" if search>1 else "主要流量入口是搜索。"
            return f"本页 {len(entries)} 家店中，{search} 家以搜索为主要入口。"
    if data.get("action")=="ad_solution_detail":
        if not data.get("total"):return "该区间暂无可归属到此方案的记录。"
        if "未归属" in note:return "部分日期尚无编号明细，仅汇总已核对的日期。"
    if key.startswith("ad_"):
        spend,cost,count=(stats.get(k) for k in ("消耗","询盘成本","询盘"))
        if key=="ad_waste" and spend is not None:return f"筛出的零询盘记录合计花费 ¥{spend:,.2f}。"
        if key in ("ad_matrix","ad_plans","ad_items","ad_keywords"):
            inquiries=[number(v) for v in column(data,"询盘")]
            spends=[number(v) for v in column(data,"消耗")]
            zeros=sum(1 for v,n in zip(spends,inquiries) if v is not None and v>0 and n==0)
            if zeros:return f"本页有 {zeros} 条记录产生了花费，询盘为零。"
            if key in ("ad_items","ad_keywords"):
                field,unit=("商品ID","款商品") if key=="ad_items" else ("关键词","个付费词")
                active={k for k,n in zip(column(data,field),inquiries) if k and n is not None and n>0}
                if active:return f"本页有 {len(active)} {unit}带来询盘。"
                return ""
        if spend is not None:
            if count==0:return f"消耗 ¥{spend:,.2f}，广告询盘为零。"
            if count is not None and count>0 and cost is not None:
                return f"消耗 ¥{spend:,.2f}，平均每条询盘 ¥{cost:,.2f}。"
            return f"消耗 ¥{spend:,.2f}。"
    return ""


def finding(name,data):
    """Use only allowed summary measures. Omit unsupported or missing values."""
    if name.startswith("shop_1688_"):return shop_finding(name.removeprefix("shop_1688_"),data)
    if name=="list_orders":
        if data.get("date_basis")=="entered":
            if (amount:=number(data.get("entry_amount"))) is not None:return f"登记金额 ¥{amount:,.2f}。"
        elif (amount:=number(data.get("signed_amount"))) is not None:
            return f"已审合同签订金额 ¥{amount:,.2f}。"
    if name=="sales_summary":
        pending,rejected=(number(data.get(k)) for k in ("pending_orders","rejected_orders"))
        if pending is not None and rejected is not None:return f"待审 {pending:,} 笔，已退回 {rejected:,} 笔。"
    if name in ("list_payments","cash_summary") and (amount:=number(data.get("net_received"))) is not None:
        basis="按合同分摊" if data.get("scoped") else "按流水"
        return f"{basis}计算，净回款 ¥{amount:,.2f}。"
    if name in ("list_inquiries","inquiry_summary"):
        effective,pending=(number(data.get(k)) for k in ("effective","pending"))
        if effective is not None and pending is not None:return f"有效 {effective:,} 条，待核 {pending:,} 条。"
    if name in ("list_deals","deal_queue") and (pending:=number(data.get("pending"))) is not None:
        return f"待核对 {pending:,} 笔。"
    return ""
