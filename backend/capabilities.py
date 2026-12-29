"""One search over the same catalogs the current turn can actually invoke."""
import re
from . import db,playbooks,shop_registry,skill_hub
from .core import Rule,need

NAME="search_capabilities"
LABEL="查找可用技能和工具"

# Small, stable scenario bundles keep the model from repeatedly searching a
# 70+ tool catalog for the same business workflow.  Members still receive only
# tools granted in the current turn.
PACKS={
    "weekly_report":("周报 月报 汇报",("list_orders","sales_summary","cash_summary","online_compare","create_workbook")),
    "inquiry_review":("询盘 客户 线索",("list_inquiries","inquiry_summary","shop_1688_inquiry_compare","shop_1688_inquiry_details","execute_script")),
    "ad_review":("广告 投放 复盘",("ad_monitor","shop_1688_ad_compare","shop_1688_ad_matrix","shop_1688_ad_trend","create_workbook")),
    "finance_reconcile":("回款 收款 财务 对账",("list_payments","cash_summary","receivables","execute_script")),
    "project_repair":("项目 代码 测试 修复",("project_files","project_edit","project_command","project_shell","project_export")),
}


def definition(tool):
    return tool(NAME,"跨技能、MCP、内置工具和已开放的平台查询按业务关键词检索。只查目录，"
                "返回本轮准确的工具名、必填参数和技能编号。检索结果不能替代业务数据。",dict(
                query=dict(type="string",minLength=1,maxLength=80)),["query"])


def run(turn,args):
    from . import shop_agent,ai_access,agent_runtime,tool_registry
    query=args["query"].strip()
    need(query,"请输入要查找的业务关键词。",422,"TASK_INPUT")
    normalized=query.casefold()
    results=[]
    # Once a turn has already obtained a business table, directory searching
    # should expose the write path directly. This prevents a model from
    # repeatedly searching skills after it has enough rows to complete a
    # requested table fill.
    if "fill_business_table" in turn.allowed and any(
        r.get("result",{}).get("success") and r.get("tool") not in {NAME,"search_skills","load_skill"}
        for r in getattr(turn,"task_records",())
    ):
        descriptor=(getattr(turn,"tool_catalog",None) or tool_registry.build_catalog(turn)).get("fill_business_table")
        if descriptor:
            return dict(summary="已取得业务数据，下一步请调用填写业务表格。",
                        items=[dict(kind="tool",name="fill_business_table",title="填写业务表格",
                                    required=descriptor.schema.get("required",[])[:32],
                                    fields=list(descriptor.schema.get("properties",{}))[:40],
                                    group=descriptor.group,origin=descriptor.origin,
                                    description=descriptor.description,
                                    parameters=descriptor.schema)])
    with db.Session() as s:
        u=turn.verify(s)
        bound = bool(getattr(turn, "knowledge", None) and turn.knowledge.public)
        if {"search_skills","load_skill"}<=turn.allowed and "library" in ai_access.flags(u):
            if bound:
                from . import knowledge
                guides = knowledge.guide(turn, "search_skills", {"query":query, "limit":8})
                skills=guides["items"]
            else:
                from . import skill_registry
                skills=skill_registry.search_items(s,u,query,shop=turn.shop,limit=10000,
                                                   unified=getattr(turn,"full_access",False))["items"]
            for g in skills:
                row=dict(kind="skill",name=g.get("load_with","load_skill"),id=g["id"],
                         title=g.get("title",g.get("name",g.get("id"))))
                for key in ("mode","source","status","missing","channel"):
                    if key in g:row[key]=g[key]
                results.append(row)
    catalog=getattr(turn,"tool_catalog",None) or tool_registry.build_catalog(turn)
    available={descriptor.name:descriptor for descriptor in catalog if descriptor.name in turn.allowed}
    for ident,(keywords,tools) in PACKS.items():
        if not any(word in normalized for word in keywords.split()):
            continue
        selected=[name for name in tools if name in available]
        if selected:
            results.append(dict(kind="bundle",name=ident,title=keywords.split()[0]+"工作包",
                                tools=selected,description="按场景按需加载的已授权工具集合"))
    for descriptor in catalog:
        key=descriptor.name
        if key==NAME or key not in turn.allowed:continue
        service=turn.external.get(key)
        title=(service["name"]+" · "+service["spec"]["name"] if service else
               agent_runtime.LABELS.get(key) or ai_access.TOOL_NAMES.get(key,key))
        match=" ".join((title,key,descriptor.description,descriptor.group)).casefold()
        # Chinese business queries are usually entered without spaces.  A
        # literal full-string match made harmless queries such as
        # “广告数据来源” return zero even when the catalog contained the
        # relevant source and ad tools.  Keep exact/space-separated matching
        # strict, and use two-character evidence for unspaced CJK text so the
        # model can discover a useful tool without repeatedly guessing names.
        terms=normalized.split()
        if len(terms)==1 and not re.search(r"[a-z0-9]",normalized) and len(normalized)>=2:
            if normalized not in match:
                grams={normalized[i:i+2] for i in range(len(normalized)-1)}
                # Prefer a useful catalog candidate over an empty result. A
                # distinctive Chinese bigram such as “广告” is enough to
                # surface the exact tool and schema for the next step.
                if not any(g in match for g in grams):continue
        elif not all(t in match for t in terms):
            continue
        schema=descriptor.schema
        row=dict(kind="mcp" if service else "tool",name=key,title=title,
                 required=schema.get("required",[])[:32],fields=list(schema.get("properties",{}))[:40],
                 group=descriptor.group,origin=descriptor.origin)
        if query.casefold()==key.casefold():
            results.insert(0, row | {"parameters":schema, "description":descriptor.description})
        else:
            results.append(row)
    if shop_registry.FIND in turn.allowed:
        try:platform=shop_registry.discover(turn.platform.keys,query)
        except Rule as exc:
            if exc.status in (401,403):raise
            results.append(dict(kind="platform",available=False,title="暂时无法核对平台目录"))
        else:
            for record in platform["items"]:
                results.append(dict(kind="platform",name=shop_registry.READ,**record))
    turn.checkpoint()
    return dict(summary=f"匹配 {len(results)} 项",items=results[:24],truncated=len(results)>24)
