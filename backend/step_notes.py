"""Public action notes from resolved tools and verified aggregates only."""
from decimal import Decimal
import re
from agent.extended_schemas import REPORTS
from agent.merchant import SPECS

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


def review(batch):
    """Name the next public stage using just the preceding batch's tool types and statuses."""
    if not batch:return "整理已有结果","查询范围已经覆盖，直接整理已有结果。"
    failed=sum(not item["result"]["success"] for item in batch)
    if failed:
        if all(item["tool"]=="load_skill" and item.get("repairable") for item in batch if not item["result"]["success"]):
            return "核对技能名称","核对可用的技能，保留已查到的数据。"
        return "核对查询范围",f"本轮有 {failed} 项未完成，正在核对可用信息。"
    tools={item["tool"] for item in batch}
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
        if shops<={"ad_plans","ad_matrix","ad_records","ad_waste"}:
            if shops=={"ad_waste"}:return "核对零询盘消耗","只统计有花费且询盘量明确为零的记录。"
            return "核对投放明细","按不同投放记录对照花费与询盘。"
        if shops<={"inquiry_details","inquiry_compare"}:
            return "整理询盘记录","按店铺和日期整理已返回的询盘信息。"
        if len(shops)==1 and (spec:=SPECS.get(next(iter(shops)))):
            return "整理"+spec.title,f"已收到 {len(batch)} 项结果，正在核对统计范围。"
    return "整理查询结果",f"已收到 {len(batch)} 项结果，正在提取与问题相关的信息。"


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
