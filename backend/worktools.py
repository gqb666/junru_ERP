"""Business projections and private work products. No model-authored paths or shell commands."""
import base64,json,math
from agent.extended_schemas import REPORTS,FILES,SHOP,TABS,DRAFTS,NATIVE
from . import db,artifacts,grids,excel,tool_scope,operations,cloud,config
from .core import need,period,txt,day,Rule,require,datestr,normalize_phone,choice,rights
from .models import Workspace

def filters(s,u,args,base):
    f={}
    if any(k in args for k in ("seller","seller_id","customer","customer_id","external_no","order_id")):
        d,_=tool_scope.snapshot(s,u,base)
        resolved=tool_scope.Directory(u,d).resolve(args)
        if resolved.get("seller_id"):f["owner"]=resolved["seller_id"]
        for key in ("customer_id","order_id"):
            if key in resolved:f[key]=resolved[key]
    for k in ("store","tool","status"):
        if k in args:f[k]=args[k]
    return f

def dataset(s,u,key,month,args):
    need(key in TABS,"未找到该报表")
    f=filters(s,u,args,month)
    if "owner" in f:need(key in ("daily","approval","manager","details","budgets","plans","contracts","online_seller","slips","clients","inquiries","changes","products"),"所选报表不支持按销售筛选，请更换报表")
    if "customer_id" in f:need(key in ("daily","clients","follows","approval","changes","contracts","budgets","details","products"),"所选报表不支持按客户筛选")
    if "store" in f:need(grids.BASE.get(key,key) in ("ads","online"),"只有投放和线上分析报表支持店铺筛选")
    if f.get("store") in operations.PROGRAMS:
        need(key in ("ad_sources","online_sources","ads","ad_stages","ad_tools"),
             "君如联营已停用，历史数据请按来源查询。全店数据请选择 1688君如。")
    return grids.business(s,u,[key],month,f)[0]

def report(s,u,tool,args):
    key=REPORTS[tool][0]
    m=period(args.get("month"))
    t=dataset(s,u,key,m,args)
    offset=args.get("offset",0);limit=args.get("limit",10)
    return dict(month=m,title=t.title,columns=t.columns,formats=t.formats,total=len(t.rows),offset=offset,rows=t.rows[offset:offset+limit])

def product(s,u,args,draw=False):
    base=period(args.get("month") or day()[:7])
    trial=bool(s.get(Workspace,"main").options.get("trial",True))
    if not draw and "worksheets" in args:return save_sheets(u,args,trial)
    key=args.get("dataset")
    if key:
        t=dataset(s,u,key,base,args)
    else:
        need(not any(k in args for k in ("seller","seller_id","customer","customer_id","store")),"自定义表格不能附带业务筛选")
        t=excel.custom(args.get("columns"),args.get("rows"),args.get("title") or "数据表")
    return save_table(u,t,args,base,trial,draw)

def save_sheets(u,args,trial):
    from . import sheet_grid
    need(set(args)<={"title","worksheets"},"独立工作表不能与其他数据源混用。")
    name=txt(args.get("title") or "工作簿","文件名",80).removesuffix(".xlsx")+".xlsx"
    raw,summary=sheet_grid.render(args["worksheets"],trial)
    return artifacts.public(artifacts.save(u,name,raw,"workbook"))|dict(summary=summary)

def save_table(u,t,args,base,trial,draw):
    """Render an already prepared table. No lookups or filters at this stage."""
    title=txt(args.get("title") or t.title,"文件名",80)
    chart=None
    if draw:chart=excel.chart_data(t,args.get("kind","bar"),args.get("x"),args.get("y"),title)
    name=title.removesuffix(".xlsx")+".xlsx"
    if "layout" in args:
        from . import workbook_layout
        need(not draw and t.key=="custom","模板只用于按列和数据行制作的工作簿。")
        raw,summary=workbook_layout.render(t,args["layout"],trial)
        return artifacts.public(artifacts.save(u,name,raw,"workbook"))|dict(summary=summary)
    raw=excel.workbook([t],base,trial,chart)
    return artifacts.public(artifacts.save(u,name,raw,"chart" if draw else "workbook",chart))

def intake(s,u,token,tool,args):
    from . import assistant,slips,shops,trading
    kind="inquiry" if tool=="create_inquiry_draft" else "slip"
    require(u,kind);require(u,"draft")
    request=config.sign("request",token.id+":"+args["request_id"])
    key="mcp:"+request
    fp=config.hash_body([kind,args])
    existing=assistant.draft_exists(s,u,key,fp)
    if existing:return dict(draft_id=existing.id,status=existing.status,replayed=True)
    item={k:v for k,v in args.items() if k!="request_id"}
    if kind=="inquiry":
        datestr(item["date"]);choice(item["platform"],shops.PLATFORMS,"平台")
        normalize_phone(item.setdefault("phone",""))
        trading.salesman(s,u,item["owner_id"],item["team"])
    else:
        need(not shops.retired(item.get("store")),"联营已停用，请选择在用店铺。")
        datestr(item["placed_on"])
        if item.get("owner_id"):trading.salesman(s,u,item["owner_id"])
        item={k:item.get(k,"") for k in slips.FIELDS}
    raw=dict(records=[item],grant=token.id,warnings=[["外部智能体起草，确认前请核对原始材料"]])
    row=assistant.put_draft(s,u,kind,"mcp","外部智能体",raw,key,fp)
    return dict(draft_id=row.id,status=row.status,replayed=False)

def run(s,u,tool,args):
    if tool in NATIVE:
        from . import native_jobs
        return native_jobs.run(s,u,tool,args)
    if tool in REPORTS:return report(s,u,tool,args)
    if tool in ("search_skills","load_skill"):
        from . import playbooks,skill_hub
        if tool=="search_skills":
            query=args.get("query","").casefold().strip()
            rows=[]
            for item in skill_hub.scan():
                line=" ".join((item["id"],item["name"],item["description"])).casefold()
                if not query or all(word in line for word in query.split()):
                    rows.append(dict(id=item["id"],title=item["name"],summary=item["description"],mode=item["access"],source=item["source"]))
            legacy=playbooks.list_for(s,u,query,args.get("offset",0),args.get("limit",10))
            rows.extend(legacy.get("items",[]))
            return dict(items=rows[:args.get("limit",10)],total=len(rows))
        try:
            return skill_hub.load(args["id"],args.get("offset",0))
        except Rule:
            return playbooks.read_page(s,u,args["id"],args.get("offset",0))
    if tool=="list_files":
        files=artifacts.listing(u);i=args.get("offset",0)
        return dict(items=[artifacts.public(x) for x in files[i:i+args.get("limit",10)]],total=len(files))
    if tool=="read_file":return artifacts.as_text(u,args["file_id"],args.get("offset",0),args.get("length",8000))
    if tool=="download_file":
        meta,blob=artifacts.read(u,args["file_id"])
        offset=args.get("offset",0)
        need(offset<len(blob),"下载偏移量超出文件大小")
        part=blob[offset:offset+196608]
        return dict(name=meta["name"],offset=offset,total=len(blob),base64=base64.b64encode(part).decode(),more=offset+len(part)<len(blob))
    if tool=="write_file":return artifacts.public(artifacts.write_text(u,args["name"],args["content"]))
    if tool in ("create_workbook","draw_chart"):return product(s,u,args,tool=="draw_chart")
    if tool=="run_python":
        try:
            data=json.loads(args.get("data_json","null"))
            json.dumps(data,allow_nan=False)
        except (ValueError,RecursionError):raise Rule("请使用有效的输入 JSON") from None
        db.release_reader(u)
        result=cloud.request(dict(action="python",code=args["code"],data=data))
        return dict(stdout=result["stdout"],engine=result["engine"])
    if tool=="list_1688_stores":
        rows=[dict(store=r["store"],status=("已开放 · 广告、流量、商品、交易" if r.get("shared") else "未向智能体开放")) for r in cloud.visible_stores(u) if r["ledger"] or r["shared"]]
        return dict(total=len(rows),items=rows)
    if tool in SHOP:
        return cloud.query(u,tool.removeprefix("shop_1688_"),args)
    raise Rule("不支持该工具",404,"NOT_FOUND")
