"""One search over the same catalogs the current turn can actually invoke."""
from . import db,playbooks,shop_registry,skill_hub
from .core import Rule,need

NAME="search_capabilities"
LABEL="查找可用技能和工具"


def definition(tool):
    return tool(NAME,"跨技能、MCP、内置工具和已开放的平台查询按业务关键词检索。只查目录，"
                "返回本轮准确的工具名、必填参数和技能编号。检索结果不能替代业务数据。",dict(
                query=dict(type="string",minLength=1,maxLength=80)),["query"])


def run(turn,args):
    from . import shop_agent,ai_access,agent_runtime,tool_registry
    query=args["query"].strip()
    need(query,"请输入要查找的业务关键词。",422,"TASK_INPUT")
    terms=query.casefold().split()
    results=[]
    with db.Session() as s:
        u=turn.verify(s)
        bound = bool(getattr(turn, "knowledge", None) and turn.knowledge.public)
        if "read_skill_file" in turn.allowed and not bound:
            from . import agent_space
            for skill in agent_space.skills_for(s, u):
                if skill["channel"] != ("agent1688" if turn.shop else "chat"):
                    continue
                line = " ".join((skill["id"], skill["name"], skill["description"])).casefold()
                if all(term in line for term in terms):
                    results.append(dict(kind="skill", name="read_skill_file", id=skill["id"],
                                        title=skill["name"], status="ready", source="custom"))
        if {"search_skills","load_skill"}<=turn.allowed and "library" in ai_access.flags(u):
            if bound:
                from . import knowledge
                guides = knowledge.guide(turn, "search_skills", {"query":query, "limit":8})
            elif turn.shop:guides=shop_agent.guides(u,query,limit=8)
            else:guides=playbooks.list_for(s,u,query,limit=8)
            for g in guides["items"]:
                results.append(dict(kind="skill",name="load_skill",id=g["id"],title=g["title"],mode=g["mode"]))
            seen={x["id"] for x in results}
            for g in (() if bound else skill_hub.available(s,u)):
                line=" ".join((g["id"],g["name"],g["description"])).casefold()
                if g["id"] not in seen and all(term in line for term in terms):
                    results.append(dict(kind="skill",name="load_skill",id=g["id"],title=g["name"],mode=g["access"],source=g["source"],status=g["status"],missing=g["missing"]))
    catalog=getattr(turn,"tool_catalog",None) or tool_registry.build_catalog(turn)
    for descriptor in catalog:
        key=descriptor.name
        if key==NAME or key not in turn.allowed:continue
        service=turn.external.get(key)
        title=(service["name"]+" · "+service["spec"]["name"] if service else
               agent_runtime.LABELS.get(key) or ai_access.TOOL_NAMES.get(key,key))
        match=" ".join((title,key,descriptor.description,descriptor.group)).casefold()
        if not all(t in match for t in terms):continue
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
