"""Read-only projections over Accio. The query surface has no raw URL, API path or merchant identifier."""
from collections import defaultdict
from datetime import date,timedelta
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP
import re
from agent import merchant as m
from agent.toolkit import check
from . import commerce as c,config
from .models import now
from .core import need,Rule,datestr,day
from .store_sources import PROGRAMS,retired
from .query_runtime import by_store

# Commercial dimension strings, never a raw merchant response, enter a result.
def label(value,width=150):
    if type(value) not in (str,int,float):return None
    text=" ".join(str(value).split())
    if not text or text.lower() in ("null","none","-","--"):return None
    text=re.sub(r"(?i)https?://\S+|[\w-]+@[\w.-]+|(?<!\d)1[3-9]\d{9}(?!\d)","[已隐藏]",text)
    if re.search(r"(?i)bearer\s|token|secret|connector[_-]?id|api[_-]?key|password|cookie|\bsession\b|<\s*(?:script|iframe|tool_call)|密钥|口令",text):return None
    return text[:width]

def code(value):
    return str(value) if type(value) in (str,int) and re.fullmatch(r"[0-9]{1,24}",str(value)) else None

def num(value):
    if type(value) is dict:value=value.get("value")
    if type(value) not in (int,str,float,Decimal):return None
    try:
        d=Decimal(str(value).replace(",","").strip())
        if d.is_finite() and abs(d)<10**15:return d
    except (InvalidOperation,ValueError):pass
    return None

def rounded(x,digits=6):
    x=num(x)
    if x is None:return None
    n=x.quantize(Decimal(1).scaleb(-digits),rounding=ROUND_HALF_UP)
    return int(n) if n==int(n) else float(n)

def ratio(a,b):
    a,b=num(a),num(b)
    return a/b if a is not None and b is not None and b>0 else None

def iso(value):
    if not value:return None
    try:return date.fromisoformat(str(value)).isoformat()
    except (ValueError,TypeError):return None

def between(args):
    end=date.fromisoformat(day())-timedelta(days=1)
    need(bool(args.get("start"))==bool(args.get("end")),"请同时提供起止日期。")
    if args.get("start"):
        start=date.fromisoformat(datestr(args["start"]))
        end=date.fromisoformat(datestr(args["end"]))
    else:start=end-timedelta(days=6)
    need(start<=end and (end-start).days<31,"请使用不超过 31 天的连续日期。")
    return start,end

def window(a,b):
    return str(a) if a==b else f"{a} 至 {b}"

def matches(value,needle):
    return not needle or str(needle).casefold() in str(value or "").casefold()

def metric(title,value,fmt="#"):
    return dict(label=title,value=label(value) if fmt=="s" else rounded(value,2 if fmt=="¥" else 6),format=fmt)

def table(cols,rows,period,note="",summary=None):
    headers=[x[0] for x in cols]
    formats=[x[1] for x in cols]
    need(len(set(headers))==len(cols) and 0<len(cols)<=40,"指标定义有误。",503)
    need(len(rows)<=20000,"明细超过两万行，请缩小范围。",422)
    def sanitize(fmt,v):
        if fmt=="s":return v[:220] if type(v)==str else label(v)
        return rounded(v,2 if fmt=="¥" else 8)
    clean=[]
    for row in rows:
        need(len(row)==len(cols),"明细列数异常。",503)
        clean.append([sanitize(f,v) for f,v in zip(formats,row)])
    if not clean and not note:note="平台未返回匹配记录，不能据此判定为零。"
    if clean and not any(value is not None for row in clean for value in row):
        raise Rule("当前返回没有可用字段，未将其计为零。",409,"SHOP_FAILED")
    return dict(columns=headers,formats=formats,rows=clean,total=len(clean),summary=summary or [],window=period,note=note)

def slice_result(report,args):
    index=args.get("offset",0)
    limit=args.get("limit",20)
    rows=report["rows"][index:index+limit]
    return report|dict(rows=rows,offset=index,more=index+len(rows)<report["total"])

def request(link,name,args):
    try:
        raw=c.rpc("call",generation=link["generation"],shop=link["key"],name=name,args=args)
    except Rule as e:
        if e.code=="CONNECTOR_LOGIN_REQUIRED":c.invalidate()
        raise
    # The audience service uses a successful empty response with this specific
    # notice. Aggregation/truncation warnings and authorization errors stay errors.
    if (name==m.ADAPTER and args.get("apiPath")=="/ad/crowd" and isinstance(raw,dict)
            and raw.get("success") is True and not raw.get("data") and not raw.get("error") and not raw.get("isError")
            and str(raw.get("errorMsg","")).split(",")[0]=="未查询到符合条件的广告人群数据"):
        return []
    if isinstance(raw,dict) and (raw.get("success") is False or raw.get("errorMsg") or raw.get("isError") or raw.get("error")):
        raise Rule("平台没有返回可核验的数据，请核对时间和店铺开通范围。",409,"SHOP_FAILED")
    if isinstance(raw,dict) and raw.get("success") is True and "data" in raw:return raw["data"]
    return raw

def get_list(raw):
    if isinstance(raw,dict) and "data" in raw:raw=raw["data"]
    need(isinstance(raw,list) and all(isinstance(x,dict) for x in raw),"平台返回格式已变化，暂不汇总。",409,"SHOP_FAILED")
    return raw

def store_name(name,private):
    need(name not in PROGRAMS,"君如联营已停用，历史投放请查来源台账。")
    names=c.alias_names(private)
    if name in names:return name
    found=[k for k in names if k.removeprefix("1688")==name]
    need(len(found)==1,"请使用已授权的店铺名称。",409,"SHOP_AUTH_REQUIRED")
    return found[0]

def authorized(name,private):
    link=c.authorized(name,private,True)
    need(link,"该店铺未向当前入口开放。请在「平台连接」中核对智能体查询开关。",409,"SHOP_AUTH_REQUIRED")
    return link

def compare_shops(args,private):
    shop_list=args.get("stores") or [k for k in c.alias_names(private) if c.authorized(k,private)]
    shop_list=[store_name(n,private) for n in shop_list]
    need(shop_list,"还没有向当前入口开放的店铺。",409,"SHOP_AUTH_REQUIRED")
    need(len(shop_list)<=6 and len(set(shop_list))==len(shop_list),"请选 1 至 6 家不同的店铺。")
    return shop_list

# Only these four read methods are admitted through Accio's general shop data tool.
def ad_read(link,kind,args,start,end):
    path=m.PATHS.get(kind,"/ad/customer")
    params={}
    if kind in ("ad_items","ad_keywords") and args.get("item"):params["offer_id"]=args["item"]
    if kind=="ad_keywords" and args.get("keyword"):params["search_keyword"]=args["keyword"]
    if kind=="ad_items" and args.get("product"):params["offer_title"]=args["product"]
    if kind in ("ad_audience","ad_regions"):
        need(not (args.get("solution_id") and args.get("campaign_id")),"请选择计划 ID 或解决方案 ID。")
        params.update(id_type="solution" if args.get("solution_id") else "campaign",
                      tag_type="prov" if kind=="ad_regions" else args.get("tag","TOTAL"))
        if args.get("campaign_id"):params["campaign_id"]=args["campaign_id"]
        if args.get("solution_id"):params["solution_order_id"]=args["solution_id"]
        if args.get("audience"):params["tag_name"]=args["audience"]
    def part(a,b):
        query=dict(dataSource="AD",apiPath=path,params=dict(params,startDate=a.strftime("%Y%m%d"),endDate=b.strftime("%Y%m%d")))
        try:
            rows=get_list(request(link,m.ADAPTER,query))
            if len(rows)>=1000 or len(rows) in (500,800):
                if a==b:
                    need(len(rows)<1000,"单日回包可能达到平台上限，请指定商品或投放计划 ID。",409,"SHOP_FAILED")
                else:raise Rule("拆分日期",409,"CONNECTOR_TOO_LARGE")
        except Rule as e:
            if e.code!="CONNECTOR_TOO_LARGE" or a==b:raise
            mid=a+timedelta(days=(b-a).days//2)
            return part(a,mid)+part(mid+timedelta(days=1),b)
        for row in rows:
            dt=iso(row.get("统计时间"))
            need(dt and a.isoformat()<=dt<=b.isoformat(),"平台返回了超出日期范围的记录，未计入汇总。",409,"SHOP_FAILED")
        return rows
    raw=[]
    grouped=path=="/ad/customer" or (path=="/ad/crowd" and params.get("tag_type")=="TOTAL")
    while start<=end:
        last=start+timedelta(days=min(30 if grouped else 3,(end-start).days))
        raw.extend(part(start,last));start=last+timedelta(days=1)
        need(len(raw)<=50000,"原始明细太多，请缩短日期区间。")
    if args.get("_exclude_joint"):
        raw=[row for row in raw if not any(retired(row.get(k)) for k in ("计划名称","解决方案名称","plan_label","广告产品分类，按BP页面展示分类"))]
    return raw

# An absent metric is unknown. No implicit zero, no average of percentages.
COUNTS={
    "spend":("消耗金额/元","消耗"),"impressions":("曝光量","展现量"),"clicks":("点击量",),
    "inquiries":("询盘数量","询盘数"),"leads":("线索数量","线索数"),"orders":("成交数量","成交订单数"),
    "revenue":("成交金额","成交订单金额"),"cart":("加入购物车数量","添加购物车数"),
    "favorite":("收藏商品数量","收藏商品数"),"submit":("加入订单数量","提交订单数"),
    "ww":("旺旺询盘数","询盘旺旺数"),"phone":("电话询盘数","询盘电话数"),
    "form":("表单询盘数","询盘表单数"),"real":("实曝光",),"support":("广告扶持流量",),
    "feedback":("反馈数量","反馈数"),"settled":("当日结算询盘量，仅询盘计费结算的计划有",)
}
KEY_METRICS=[
    ("spend","消耗","¥"),("impressions","展现","#"),("clicks","点击","#"),("ctr","点击率","%"),
    ("cpc","平均点击成本","¥"),("inquiries","询盘","#"),("cvr","询盘转化率","%"),("cpl","询盘成本","¥"),
    ("leads","线索","#"),("orders","成交笔数","#"),("revenue","成交金额","¥"),("roas","成交额/消耗","#"),
    ("cart","加购","#"),("favorite","收藏商品","#"),("submit","提交订单","#"),("feedback","反馈","#")]
SPLITS=[("ww","旺旺询盘","#"),("phone","电话询盘","#"),("form","表单询盘","#"),("real","实曝光","#"),("support","广告扶持流量","#")]

def ad_metrics(rows):
    total={}
    for key,options in COUNTS.items():
        vals=[num(next((r[x] for x in options if x in r),None)) for r in rows]
        total[key]=sum(vals,Decimal(0)) if vals and all(x is not None for x in vals) else None
    for k,a,b in (("ctr","clicks","impressions"),("cpc","spend","clicks"),("cpl","spend","inquiries"),
                  ("cvr","inquiries","clicks"),("roas","revenue","spend")):
        total[k]=ratio(total[a],total[b])
    return total

def ad_summary(data):
    return [metric(t,data[k],fmt) for k,t,fmt in KEY_METRICS if k in ("spend","clicks","inquiries","cpl","ctr","impressions")]

def dimensions(r):
    return {"date":iso(r.get("统计时间")),"category":label(r.get("广告产品分类，按BP页面展示分类")),
        "solution":label(r.get("解决方案名称")),"plan":label(r.get("计划名称")),
        "solution_type":label(r.get("解决方案类型")),"plan_type":label(r.get("计划类型")),
        "label":label(r.get("plan_label") or r.get("方案标签")),"kind":label(r.get("plan_type")),
        "spot":label(r.get("CPT广告位")),"item":code(r.get("商品ID")),"product":label(r.get("商品标题")),
        "keyword":label(r.get("关键词")),"budget":num(r.get("预算"))}

def filtered_records(raw,args):
    for row in raw:
        dims=dimensions(row)
        if any(args.get(k) and args[k]!=dims[k] for k in ("plan","category","solution","label","item")):continue
        if any(not matches(dims[k],args.get(k)) for k in ("keyword","product")):continue
        yield dims,row

def order_by(rows,index,key):
    if index is None:return
    def score(row):
        value=row[index] if key=="date" else num(row[index])
        return (value is None,value if key=="date" or value is None else -value)
    rows.sort(key=score)

def audience_table(raw,kind,args,period):
    tag="prov" if kind=="ad_regions" else args.get("tag","TOTAL")
    id_type="solution" if args.get("solution_id") else "campaign"
    values=[("曝光pv","展现","#"),("点击pv","点击","#"),("消耗","消耗","¥"),("曝光uv","曝光UV","#"),
            ("点击uv","点击UV","#"),("询盘uv","询盘UV","#"),("优质询盘uv","优质询盘UV","#"),
            ("线索uv","线索UV","#"),("支付uv","支付UV","#"),("询盘1d","1日询盘","#"),
            ("支付金额1d","1日支付","¥"),("询盘15d","15日询盘","#"),("支付金额15d","15日支付","¥")]
    rows=[]
    for r in raw:
        if r.get("标签类型")!=tag or r.get("ID类型")!=id_type:continue
        ident=code(r.get("计划ID/解决方案ID"))
        if (args.get("campaign_id") or args.get("solution_id")) and ident!=(args.get("campaign_id") or args.get("solution_id")):continue
        area=label(r.get("标签名字") or r.get("标签类型值"))
        if not matches(area,args.get("audience")):continue
        rows.append([iso(r.get("统计时间")),ident,code(r.get("解决方案ID")),label(tag),area]+[r.get(k) for k,_,_ in values])
    cols=[("日期","s"),("计划ID" if id_type=="campaign" else "归因方案ID","s"),("解决方案ID","s"),("维度","s"),
          ("省份" if tag=="prov" else "人群","s")]+[(n,f) for _,n,f in values]
    order_by(rows,7,"spend")
    return table(cols,rows,period,"按平台返回的计划或方案 ID 区分。人群及归因周期可能重叠，不跨标签累加。")

def campaign_table(link,action,args,*,store=None,plan_rows=None):
    start,end=between(args);period=window(start,end)
    k=action
    if action=="ad_waste":
        k={"plan":"ad_plans","item":"ad_items","keyword":"ad_keywords"}[args.get("dimension","plan")]
        need(not any(args.get(x) for x in ("solution","plan","label","category")) or k=="ad_plans",
             "按商品或关键词筛选时不能套用计划级条件。")
    if plan_rows:
        records=plan_rows(store,link,start,end)
    else:
        raw=ad_read(link,k,args,start,end)
        if k in ("ad_audience","ad_regions"):return audience_table(raw,k,args,period)
        records=filtered_records(raw,args)
    fields=[("plan","计划名称"),("solution","解决方案"),("category","广告产品"),("budget","预算档位"),("label","计划标签"),("plan_type","计划类型"),("kind","推广类型"),("solution_type","方案类型"),("spot","CPT广告位")]
    if k=="ad_items":fields=[("item","商品ID"),("product","商品标题"),("plan","计划名称"),("solution","解决方案"),("label","方案标签"),("plan_type","计划类型")]
    if k=="ad_keywords":fields=[("keyword","关键词"),("item","商品ID")]
    if k=="ad_solutions":fields=[("solution","解决方案"),("category","广告产品"),("solution_type","方案类型")]
    if k=="ad_trend":fields=[("date","日期")]
    if k=="ad_records":fields=[("date","日期")]+fields
    sections=defaultdict(list)
    for dims,r in records:
        key=tuple(dims[field] for field,_ in fields)
        if k=="ad_records":key+=(len(sections),)
        sections[key].append(r)
    metrics=list(KEY_METRICS)
    if k!="ad_keywords":metrics+=SPLITS
    if k=="ad_records":
        metrics += [("settled","结算询盘","#"),("visitors","广告访客（仅CPC）","#")]
    output=[];selected=[]
    for group,items in sections.items():
        values=ad_metrics(items)
        if action=="ad_waste":
            if values["spend"] is None or values["spend"]<=0 or values["inquiries"]!=0 or values["spend"]<num(args.get("min_spend",0)):continue
        if k=="ad_records":values["visitors"]=items[0].get("广告访客数去重只有cpc")
        output.append([*group[:len(fields)],*(values[key] for key,_,_ in metrics),len(items)])
        selected.extend(items)
    cols=[(heading,"¥" if key=="budget" else "s") for key,heading in fields]+[(name,fmt) for key,name,fmt in metrics]+[("明细行数","#")]
    sort=args.get("sort","date" if k in ("ad_trend","ad_records") else "spend")
    positions={key:len(fields)+i for i,(key,*_) in enumerate(metrics)}
    if k in ("ad_trend","ad_records"):positions["date"]=0
    need(sort in positions,"当前视图不能按该列排序。")
    order_by(output,positions[sort],sort)
    note={"ad_keywords":"按商品和引流词汇总，平台没有提供关键词对应的计划名。",
          "ad_items":"按商品和原计划名统计。只有推广商品的记录可下钻至引流词。",
          "ad_records":"保留每日原始记录。同名同日可能有多笔，预算不是消耗。",
          "ad_trend":"只展示有平台记录的日期，缺失日期不补零。",
          "ad_solutions":"按解决方案与广告产品分组。方案名缺失的记录保留广告产品原名。"}.get(k,
          "同名计划按预算档位、广告产品和标签区分。档位变动可能产生多行，不能据此推断计划个数。")
    if action=="ad_waste":note="仅列区间内合计有消耗且明确为零询盘的对象，不代表没有成交。"
    if not output:note="本次未返回匹配记录。"+note
    elif any(iso(r["统计时间"]) for r in selected):
        dates={iso(r["统计时间"]) for r in selected}
        note+=f" 区间 {(end-start).days+1} 天，其中 {len(dates)} 天有匹配记录。"
    if end.isoformat()>=day():note+=" 当日数据可能尚未结算。"
    return table(cols,output,period,note,ad_summary(ad_metrics(selected)) if selected else [])

def business_args(action,args):
    days=args.get("days",7)
    device=args.get("device","ALL")
    page=str(args.get("page",1))
    period=f"RECENT_{days}"
    if action in ("metrics","traffic","source_compare","traffic_keywords","rank","customers"):
        return dict(date_type=period,device=device)
    if action in ("trade_index","abnormal"):
        return dict(dateType=period,device="APP" if action=="abnormal" and device=="WIRELESS" else device)
    if action=="regions":return dict(dateType=period,pageSize="20",page=page)
    if action in m.TOP:return dict(rangeType=period,orderBy=m.TOP[action],device=device,page=page,pageSize="20",order="desc")
    if action in m.HEALTH:return dict(code=m.HEALTH[action])
    if action in ("product","diagnosis"):return dict(ITEM_ID=args["item"])
    if action in ("price","stock"):return dict(offerId=int(args["item"]))
    if action=="items":return dict(strategy=args.get("strategy","comprehensive"),limit=100)
    if action=="product_search":return dict(keyword=args["keyword"],page=int(page),page_size=20)
    if action=="registered":return {"keyword":args["keyword"]} if args.get("keyword") else {}
    if "date" in args:
        q=dict(query_date=datestr(args["date"]))
        if action=="traffic_trend":q["days"]=days
        return q
    return {}

def period_of(raw,args):
    d=raw.get("date_range",{}) if isinstance(raw,dict) else {}
    start=iso(d.get("start") or d.get("start_date"))
    end=iso(d.get("end") or d.get("end_date"))
    if start and end:return window(start,end)
    if "date" in args:return args["date"]
    if "days" in args:return f'平台近 {args["days"]} 天'
    return "平台统计周期"

def search_terms(link,raw,args):
    """Some stores return the traffic breakdown without its optional keywords.
    The dedicated search report has only a seven-day, all-device view.
    Preserve its own cutoff, never label older rows as the requested dates.
    """
    traffic=raw.get("traffic") if isinstance(raw,dict) else None
    if not isinstance(traffic,dict) or traffic.get("top_search_keywords") is not None:
        return named("traffic_keywords",raw,args)
    period=period_of(raw,args)
    cols=[("搜索词","s"),("访客","#")]
    def missing():
        return table(cols,[],period,"平台未提供这个周期和设备的进店搜索词，不能判定为零。付费引流词另计。")
    dates=raw.get("date_range") or {}
    end=iso(dates.get("end") or dates.get("end_date"))
    if args["days"]!=7 or args.get("device","ALL")!="ALL" or not end:return missing()
    try:
        rows=get_list(request(link,m.SPECS["search_channel"].provider,dict(query_date=end)))
    except Rule as e:
        if e.code in ("SHOP_FAILED","CONNECTOR_PROVIDER_FAILED"):return missing()
        raise
    last=max((d for r in rows if (d:=iso(r.get("日期"))) and d<=end),default=None)
    if not last:return missing()
    values=[]
    for row in rows:
        if iso(row.get("日期"))!=last:continue
        word=label(row.get("进店关键词"))
        if word and matches(word,args.get("keyword")):values.append([word,row.get("近7天访客数")])
    note="来源为搜索词表现，按进店词统计访客，和付费引流词分开。"
    if last!=end:note=f"所查流量截至 {end}，搜索词仅更新至 {last}，单独列示，不能与所查期间合并。"+note
    if not values:note="未返回匹配的进店搜索词。"+note
    return table(cols,values,"近7天，截至 "+last,note)

def project(raw,cols,period,note="",summary=None):
    def lookup(row,key):
        if callable(key):return key(row)
        v=row
        for part in key.split("."):
            if not isinstance(v,dict):return None
            v=v.get(part)
        if type(v)==dict:return v.get("value")
        return v
    def value(row,key,fmt):
        item=lookup(row,key)
        if fmt=="s":return label(item)
        if fmt=="id":return code(item)
        if fmt=="date":return iso(item)
        return item
    headers=[(n,fmt if fmt in ("#","%","¥") else "s") for n,key,fmt in cols]
    return table(headers,[[value(r,k,f) for _,k,f in cols] for r in get_list(raw)],period,note,summary)

def pairs(raw,fields,period,note=""):
    need(isinstance(raw,dict),"平台未返回可读指标。",409,"SHOP_FAILED")
    rows=[]
    for t,key in fields:
        item=raw
        for part in key.split("."):
            if type(item)!=dict:break
            item=item.get(part)
        if num(item) is None:continue
        rows.append([t,num(item),num(item.get("cycleCrc")) if isinstance(item,dict) else None])
    need(rows,"平台未提供该项目的指标，请核对店铺和时间。",409,"SHOP_FAILED")
    return table([("指标","s"),("平台值","#"),("环比","%")],rows,period,note)

DATE_FIELDS={
 "traffic_overview":[("对比日","period","s"),("日期","ds","date"),("访客UV","uv","#"),("浏览PV","pv","#"),("UVCTR（平台原值）","uvctr","#")],
 "traffic_trend":[("日期","日期","date"),("访客UV","uv","#"),("浏览PV","pv","#"),("UVCTR（平台原值）","UVCTR","#")],
 "channel_traffic":[("对比日","period","s"),("日期","ds","date"),("全渠道展现","全渠道品和店的曝光次数","#"),("搜索展现","搜索渠道品和店的曝光次数","#"),("搜索访客","搜索渠道uv","#"),("广告展现","广告渠道曝光次数","#"),("广告点击","广告渠道点击","#"),("广告访客","广告渠道uv","#"),("广告引导买家","广告引导的买家数","#")],
 "search_channel":[("进店关键词","进店关键词","s"),("截止日","日期","date"),("近7天展现","近7天展现次数","#"),("近7天访客","近7天访客数","#"),("展现环比","近7天展现次数环比率","%"),("访客环比","近7天访客数环比率","%")],
 "recommend_channel":[("推荐流量","推荐流量","#"),("推荐点击","推荐点击","#"),("推荐访客","推荐访客数","#")],
 "ad_channel":[("广告展现","ad_pv","#"),("广告点击","ad_clk","#"),("广告消耗（平台原值）","ad_cost","#"),("CPC点击","cpc_ad_clk","#"),("CPC消耗（平台原值）","cpc_ad_cost","#"),("点击成本（平台原值）","cpc_ad_cpc","#")],
 "benchmark":[(k,k,"%" if "环比" in k else "#") for k in ("店铺近7天pv","店铺自然流量近7天pv","店铺广告流量近7天pv","近7天同行平均pv","近7天优秀同行pv","店铺近7天pv环比","近7天同行平均pv环比","近7天优秀同行pv环比")],
 "product_status":[("日期","日期","date"),("商品ID","商品id","id"),("事件","事件名","s"),("数据周期","数据周期","s"),("浏览量占比","商品浏览量店铺占比","%"),("交易额占比","商品交易额店铺占比","%")],
}

def named(key,raw,args):
    period=period_of(raw,args)
    if key in DATE_FIELDS:
        rows=get_list(raw);note=""
        if key=="traffic_trend":
            end=date.fromisoformat(args["date"]);start=end-timedelta(days=args.get("days",7)-1)
            period=window(start,end)
            rows=[r for r in rows if start.isoformat()<=(iso(r.get("日期")) or "")<=end.isoformat()]
            rows.sort(key=lambda r:iso(r["日期"]))
            note="按实际日期保留区间内的记录。访客 UV 逐日去重，不能加总为区间人数。"
        if key in ("channel_traffic","traffic_overview"):
            rows.sort(key=lambda r:iso(r.get("ds")) or "",reverse=True)
            note="平台分别提供当日和对照日期，各行单独查看。"
        if key=="search_channel":
            rows=[r for r in rows if matches(r.get("进店关键词"),args.get("keyword"))]
            stamps=sorted({iso(r.get("日期")) for r in rows if iso(r.get("日期"))})
            if stamps:period="近7天，截至 "+stamps[-1]
            note="按平台实际截止日统计，含自然进店词。只看广告引流词请选择「付费引流词」。"
        return project(rows,DATE_FIELDS[key],period,note)
    if key in ("traffic","traffic_keywords"):
        traffic=raw.get("traffic",{}) if isinstance(raw,dict) else {}
        title="来源访客按渠道统计，同一访客可能出现在多个入口。"
        if key=="traffic_keywords":
            source=get_list(traffic.get("top_search_keywords"))
            return project([r for r in source if matches(r.get("keyword"),args.get("keyword"))],
                [("搜索词","keyword","s"),("访客","visitors","#")],period,"平台返回的热门进店词，不代表所有关键词。")
        source=get_list(traffic.get("sources"))
        rows=[r for r in source if matches(str(r.get("cate",""))+" "+str(r.get("name","")),args.get("channel"))]
        rows.sort(key=lambda r:num(r.get("visitors")) or 0,reverse=True)
        summary=[metric(n,traffic.get(k),f) for n,k,f in [("新访客占比","new_visitor_ratio","%"),("跳失率","bounce_rate","%"),("平均访问页数","avg_page_per_visit","#"),("移动端占比","mobile_ratio","%")] if num(traffic.get(k)) is not None]
        return project(rows,[("入口","name","s"),("来源类型","cate","s"),("访客","visitors","#"),("访客占比","ratio","%")],period,title,summary)
    if key=="metrics":
        info=get_list(raw.get("core_metrics") if isinstance(raw,dict) else None)
        rows=[]
        for x in info:
            trend=raw.get("trend",{}).get(x.get("metric_code"),{})
            rows.append([label(x.get("metric_name")),x.get("my_value"),x.get("peer_avg"),x.get("ratio_to_peer"),
                trend.get("year_on_year"),trend.get("week_on_week"),label(x.get("rating"))])
        return table([("核心指标","s"),("本店","#"),("同行平均","#"),("与同行比值","#"),("同比","#"),("环比","#"),("平台评价","s")],
                     rows,period,"各项数值按平台原值展示。")
    if key=="trade_index":
        return pairs(raw,[("支付金额（元）","payAmt"),("支付买家","payByrCnt"),("支付转化率（原值）","payRate"),
            ("新买家","payNewByrCnt"),("老买家","payOldByrCnt"),("支付子订单","payMordCnt"),("客单价","perByrAmt"),
            ("成功退款额（元）","rfdSucAmt"),("下单金额（元）","crtOrdAmt"),("下单买家","crtByrCnt")],period)
    if key=="customers":
        return pairs(raw.get("customer",{}),[("客户总数","customer_count"),("支付买家","buyer_count.my_value"),
            ("新客占比","new_customer_ratio"),("老客占比","old_customer_ratio"),("新客支付额","new_customer_gmv"),
            ("老客支付额","old_customer_gmv"),("客单价","avg_order_value"),("复购率","repurchase_rate.my_value"),
            ("回头率","buyer_return_rate.my_value")],period,"比率按平台原值展示。")
    if key=="rank":
        part=raw.get("industry_rank",raw)
        return pairs(part,[("行业排名","rank"),("本行业店铺数","industry_total"),("排名百分位","rank_percentile"),("支付金额","my_pay_amount")],period)
    if key=="fulfillment":
        return pairs(raw,[("待付款","overview.pending_payment_cnt"),("待发货","overview.pending_ship_cnt"),
            ("待收货","overview.pending_receive_cnt"),("即将超时","timeout_risk.about_to_timeout_cnt"),("已超时","timeout_risk.already_timeout_cnt")],period)
    if key=="compliance":
        return pairs(raw,[("处罚分数","punish_score"),("商品预警","item_alert.cnt"),("处罚预警","punish_warning.cnt"),("新增预警","punish_warning.new_cnt"),
            ("法律预警","legal_alert.cnt"),("违规次数","fake_times")],period)
    if key=="feedback":
        ratings=raw.get("rating_overview",{})
        return project(ratings.get("distribution",[]),[("星级","rate","#"),("评价数","cnt","#")],period,
                       summary=[metric("总评价",ratings.get("total_cnt")),metric("低分评价",ratings.get("low_score_cnt")),metric("低分占比",ratings.get("low_score_ratio"),"%")])
    if key=="registered":
        return project(raw,[("活动名称",lambda r:r.get("activityName") or r.get("name"),"s"),("活动ID","activityId","id"),
                            ("活动状态","status","s"),("访客","uv","#"),("支付金额","payAmt","¥")],"近30天")
    if key=="regions" or key in m.TOP:
        note=f"平台第 {args.get('page',1)} 页，最多 20 条。"
        if isinstance(raw,dict) and type(raw.get("recordCount")) is int:note+=f"平台共 {raw['recordCount']} 条。"
        if key=="regions":return project(raw,[("省份","attributeValue","s"),("支付买家","payBuyerNum","#"),("买家占比","payBuyerNumRate","%")],period,note)
        return project(raw,[("商品ID","item.offerId","id"),("商品标题","item.offerTitle","s"),("展现","revealCnt","#"),("访客","uv","#"),
            ("支付买家","payByrCnt","#"),("支付金额","payAmt","¥"),("支付转化率","payRate","%"),("新买家","payNewByrCnt","#"),
            ("复购买家","itemMultiByrCnt","#"),("支付件数","payItemQty","#")],period,note)
    if key=="items":
        rows=[r for r in get_list(raw) if (not args.get("item") or code(r.get("item_id"))==args["item"]) and matches(r.get("title"),args.get("product"))]
        return project(rows,[("商品ID","item_id","id"),("商品标题","title","s"),("类目","cate_name","s"),("状态","itm_status","s"),("展现","imps_cnt_1d","#"),
            ("广告展现","ad_imps_cnt_1d","#"),("广告消耗（原值）","ad_cost_1d","#"),("访客","ipv_uv_1d","#"),("加购人数","cart_uv_1d","#"),
            ("支付买家","pay_ord_byr_cnt_1d","#"),("支付额（原值）","pay_ord_amt_1d","#"),("退款（原值）","suc_rfd_amt_1d","#"),("库存","itm_stock","#")],
            "平台最近 1 天","按平台返回的商品圈选结果筛选，非全店合计。")
    if key=="product_search":
        return project(raw,[("商品ID","itemId","id"),("标题","title","s"),("状态","status","s"),("最低价","minPrice","¥"),("最高价","maxPrice","¥")],
                       "店内搜索",f"第 {args.get('page',1)} 页，最多 20 条。")
    if key=="abnormal":
        return project(raw,[("商品ID","itemId","id"),("商品标题","offerTitle","s"),("异常原因","reason","s"),("访客","valueMap.uv","#"),("支付金额","valueMap.payAmt","¥")],period)
    if key in ("product","diagnosis"):
        data=raw.get("enhancements",{}).get("diagnosisActions",{}).get("data",{})
        need(code(data.get("offerId") or raw.get("itemId"))==args["item"],"商品与平台返回的 ID 不符。",409)
        metrics=data.get("metrics",{})
        fields=[("yesterday","昨日"),("last7d","近7天"),("last30d","近30天"),("current","当前")]
        rows=[[name,metrics[k].get("visitorVolume"),metrics[k].get("saleVolume"),metrics[k].get("saleAmount"),
               metrics[k].get("visitorVolumeCrr"),metrics[k].get("saleVolumeCrr")] for k,name in fields if isinstance(metrics.get(k),dict)]
        note="多个统计周期互相覆盖。"
        if key=="diagnosis":
            labels=[label(i.get("title") or i.get("name"),52) for i in (data.get("optimizeCardList") or []) if isinstance(i,dict)]
            note+=" 平台提示"+("、".join(filter(None,labels))[:245] or "暂未返回具体优化项。")
        return table([("周期","s"),("访客","#"),("销量","#"),("成交额（平台原值）","#"),("访客环比","#"),("销量环比","#")],rows,"商品 "+args["item"],note,
                     [metric("商品",data.get("title") or raw.get("title"),"s")])
    if key=="price":
        need(code(raw.get("offerId"))==args["item"],"商品与平台返回的 ID 不符。",409)
        return project(raw.get("skuData",[]),[("规格ID","skuId","id"),("价格","price","¥"),("零售价","retailPrice","¥")],"商品 "+args["item"])
    if key=="stock":
        offer=raw.get("offer",{})
        need(code(offer.get("product",{}).get("id") or offer.get("offerId"))==args["item"],"商品与平台返回的 ID 不符。",409)
        return project(offer.get("skus",[]),[("规格ID","skuId","id"),("可用库存","availableStock","#"),("在售数量","amountOnSale","#"),
            ("预占数量","witholdingQuantity","#")],"商品 "+args["item"])
    raise Rule("暂不支持该口径。",422)

def breakdown(action,args,private,*,plan_rows=None):
    """Keep a fair per-store sample for chat, and every row for the browser/export."""
    shops=compare_shops(args,private)
    ads=action=="ad_matrix"
    if ads:
        start,end=between(args)
        period=window(start,end)
        cols=[("店铺","s"),("计划名称","s"),("解决方案","s"),("广告产品","s")]+[(t,f) for _,t,f in KEY_METRICS[:12]]+[("取数状态","s")]
        sort=args.get("sort","spend")
        position=next((p for p,(k,_,_) in enumerate(KEY_METRICS[:12],4) if k==sort),None)
        need(position is not None,"请选择投放指标排序。")
    else:
        period=datestr(args["date"])
        cols=[("店铺","s"),("访客UV","#"),("浏览PV","#"),("搜索访客","#"),("搜索展现","#"),("广告访客","#"),
              ("广告展现","#"),("广告点击","#"),("广告点击率","%"),("广告引导买家","#"),("取数状态","s")]
    def read_shop(name):
        group=[];matched=[]
        try:
            link=authorized(name,private)
            if ads:
                records=plan_rows(name,link,start,end) if plan_rows else filtered_records(ad_read(link,action,args,start,end),args)
                buckets=defaultdict(list)
                for d,r in records:
                    buckets[(d["plan"],d["solution"],d["category"])].append(r)
                for dims,items in buckets.items():
                    values=ad_metrics(items)
                    group.append([name,*dims,*(values[k] for k,_,_ in KEY_METRICS[:12]),"已核对"])
                    matched.extend(items)
                order_by(group,position,sort)
            else:
                def single(tool):
                    rows=get_list(request(link,tool,dict(query_date=period)))
                    return next((r for r in rows if iso(r.get("ds"))==period),{})
                shop=single("get_traffic_overview")
                traffic=single("get_channel_traffic")
                if shop or traffic:
                    views=traffic.get("广告渠道曝光次数")
                    clicks=traffic.get("广告渠道点击")
                    group.append([name,shop.get("uv"),shop.get("pv"),traffic.get("搜索渠道uv"),
                        traffic.get("搜索渠道品和店的曝光次数"),traffic.get("广告渠道uv"),views,clicks,ratio(clicks,views),
                        traffic.get("广告引导的买家数"),"已核对" if shop and traffic else "部分返回"])
            c.verify_snapshot(link)
            if not group:raise Rule("无匹配记录",409,"EMPTY")
            return group,link,matched
        except Rule as e:
            if e.code in ("CONFLICT","CONNECTOR_STALE","CONNECTOR_LOGIN_REQUIRED"):raise
            status="无匹配记录" if e.code=="EMPTY" else "未开放" if e.code=="SHOP_AUTH_REQUIRED" else "未能取数"
            return [[name]+[None]*(len(cols)-2)+[status]],None,[]
    batches=[];all_rows=[];complete=True
    for group,link,matched in by_store(shops,read_shop):
        if link:c.verify_snapshot(link)
        else:complete=False
        batches.append(group)
        all_rows.extend(matched)
    # Round-robin by rank prevents a high-spending shop from filling the first page.
    output=[rows[n] for n in range(max(map(len,batches))) for rows in batches if len(rows)>n]
    note=("店内按计划名、方案和广告产品汇总，同名的预算档位合并。每家先展示第 1 项，再依次展示第 2 项。"
          if ads else "仅使用所选日期，不把平台同时返回的对照日期计入。搜索和广告访客可能重叠。")
    if not complete:note+=" 有店铺未返回数据，已标明状态。"
    return table(cols,output,period,note,ad_summary(ad_metrics(all_rows)) if ads and complete else [])

def compare(action,args,private,*,plan_rows=None):
    if action=="inquiry_compare":
        from . import merchant_inquiries
        return merchant_inquiries.compare(args,private)
    if action in ("ad_matrix","channel_compare"):return breakdown(action,args,private,plan_rows=plan_rows)
    stores=compare_shops(args,private)
    ad=action=="ad_compare"
    if ad:
        start,end=between(args)
        period=window(start,end)
        cols=[("店铺","s")]+[(t,f) for _,t,f in KEY_METRICS[:12]]+[("消耗最高的计划","s"),("有记录天数","#"),("取数状态","s")]
    else:
        period=f"近 {args.get('days',7)} 天"
        cols=[("店铺","s"),("主要流量入口","s"),("入口访客","#"),("搜索访客","#"),("新访客占比","%"),
              ("跳失率","%"),("平均访问页数","#"),("主要搜索词","s"),("统计期间","s"),("取数状态","s")]
    def read_shop(store):
        try:
            link=authorized(store,private)
            if ad:
                records=plan_rows(store,link,start,end) if plan_rows else filtered_records(ad_read(link,action,args,start,end),args)
                plans=defaultdict(list)
                raw=[]
                for dims,r in records:
                    raw.append(r)
                    if dims["plan"]:plans[dims["plan"]].append(r)
                if not raw:raise Rule("无匹配记录",409,"EMPTY")
                vals=ad_metrics(raw)
                high=max(plans,key=lambda x:ad_metrics(plans[x])["spend"] or 0,default=None)
                dates={iso(r["统计时间"]) for r in raw}
                row=[store]+[vals[k] for k,_,_ in KEY_METRICS[:12]]+[high,len(dates)]
            else:
                raw=request(link,m.SPECS[action].provider,business_args(action,args))
                data=raw.get("traffic") if isinstance(raw,dict) else None
                sources=get_list(data.get("sources")) if data else []
                if not sources:raise Rule("无匹配记录",409,"EMPTY")
                first=max(sources,key=lambda r:num(r.get("visitors")) or 0)
                keywords=get_list(data.get("top_search_keywords") or [])
                word=max(keywords,key=lambda r:num(r.get("visitors")) or 0,default={})
                organic=next((r.get("visitors") for r in sources if r.get("name")=="搜索"),None)
                row=[store,label(first.get("name")),first.get("visitors"),organic,data.get("new_visitor_ratio"),
                     data.get("bounce_rate"),data.get("avg_page_per_visit"),label(word.get("keyword")),period_of(raw,args)]
            c.verify_snapshot(link)
            return row+["已核对"],link,raw if ad else []
        except Rule as e:
            if e.code in ("CONFLICT","CONNECTOR_STALE","CONNECTOR_LOGIN_REQUIRED"):raise
            error="无匹配记录" if e.code=="EMPTY" else "未开放" if e.code in ("SHOP_AUTH_REQUIRED","FORBIDDEN") else "未能取数"
            return [store]+[None]*(len(cols)-2)+[error],None,[]
    rows=[];matched=[];partial=False
    for row,link,raw in by_store(stores,read_shop):
        if link:c.verify_snapshot(link)
        else:partial=True
        rows.append(row)
        matched.extend(raw)
    summary=[]
    if ad:
        k=args.get("sort","spend")
        sort_index=next((i for i,x in enumerate(KEY_METRICS[:12],1) if x[0]==k),None)
        need(sort_index is not None,"对比表不支持按日期排序。")
        order_by(rows,sort_index,k)
        if not partial:summary=ad_summary(ad_metrics(matched))
    note=("各店独立核算，店内按计划原名汇总确定消耗最高的计划。成本按总消耗和总数量重算。"
          if ad else "主要入口按访客排序。不同入口可能重复，不累计为店铺访客数。")
    if partial:note="有店铺未返回可比数据，留空项不能按零计。"+note
    return table(cols,rows,period,note,summary)

def run(action,args,*,private=False,full=False,previews=None,original=False,exclude_joint=False,plan_rows=None):
    need(action in m.SPECS and type(args) is dict,"请选择查询项目。")
    try:check("shop_1688_"+action,args)
    except ValueError:raise Rule("请核对店铺、日期和查询条件。") from None
    spec=m.SPECS[action]
    if exclude_joint and spec.provider==m.ADAPTER:args=args|{"_exclude_joint":True}
    if action in m.COMPARE:
        data=compare(action,args,private,plan_rows=plan_rows)
        store="、".join(dict.fromkeys(row[0] for row in data["rows"]))
    else:
        store=store_name(args["store"],private)
        if action in m.DIRECT:
            from . import merchant_tools
            params={} if action=="products" else {"query_date":args["date"]}
            value=merchant_tools.read(spec.provider,store,params,private)
            return dict(store=store,days=int(bool(params)),device="ALL",at=value["at"],report_json=value["report_json"],
                        **({"date":args["date"]} if params else {}))
        if spec.provider==m.ADAPTER:between(args)
        link=authorized(store,private)
        if action=="inquiry_details":
            from . import merchant_inquiries
            data=merchant_inquiries.details(link,store,args,previews,original=original)
        elif spec.provider==m.ADAPTER:data=campaign_table(link,action,args,store=store,plan_rows=plan_rows)
        else:
            try:response=request(link,spec.provider,business_args(action,args))
            except Rule as e:
                if action=="rank" and e.code in ("CONNECTOR_PROVIDER_FAILED","SHOP_FAILED"):
                    raise Rule("平台暂未提供该店的行业排名，可改查「行业流量对照」。",409,"RANK_UNAVAILABLE") from None
                raise
            scope=args.copy()
            if any(x in spec.fields.split() for x in ("period","days")):scope.setdefault("days",7)
            try:
                data=search_terms(link,response,scope) if action=="traffic_keywords" else named(action,response,scope)
            except (AttributeError,TypeError,KeyError,IndexError,ValueError):
                raise Rule("当前店铺的指标格式有变化，暂时无法核对。",409,"SHOP_FAILED") from None
        c.verify_snapshot(link)
    result=data|dict(store=store[:100],action=action,title=spec.title,at=now())
    if full:return result
    return slice_result(result,args)
