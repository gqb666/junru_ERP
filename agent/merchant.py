"""The only source for store analytics is the workspace's own Accio connector.

The public contract exposes business dimensions, never provider addresses, raw
method names, merchant identifiers or access credentials.
"""
from typing import NamedTuple

class Spec(NamedTuple):
    group:str
    title:str
    provider:str
    fields:str=""
    details:str=""

AD="广告投放"
FLOW="店铺流量"
ITEM="商品分析"
BIZ="经营分析"
CARE="客户与服务"
ADAPTER="1688_query_shop_data"
SPECS={}
def add(key,group,title,provider,fields="",details=""):
    SPECS[key]=Spec(group,title,provider,fields,details)

ad_dates="start end "
common="solution plan category label "
add("ad_plans",AD,"投放计划",ADAPTER,ad_dates+common+"sort",
    "按实际计划名称、分类和标签查预算、展现、点击、消耗、询盘成本与成交。相同名称跨预算分档，逐条核对用 ad_records。")
add("ad_compare",AD,"各店广告对比",ADAPTER,ad_dates+"stores sort",
    "比较各店广告消耗、曝光、点击率、询盘成本、成交和消耗最高的计划。默认全部已开放店铺，各店独立取数。")
add("ad_matrix",AD,"各店投放明细",ADAPTER,ad_dates+"stores "+common+"sort",
    "一次比较三家或指定多家店的具体方案、计划、广告产品、花费与询盘。按店内排名交替显示，同名预算档位合并。")
add("ad_solutions",AD,"推广方案",ADAPTER,ad_dates+common+"sort",
    "看广告产品分类、解决方案名称与类型的投放效果。下钻计划用 ad_plans。")
add("ad_records",AD,"计划逐日明细",ADAPTER,ad_dates+common+"sort",
    "保留平台的每条投放记录、日期和预算，同名同日也不合并，可按原计划名或标签核对。")
add("ad_trend",AD,"投放趋势",ADAPTER,ad_dates+common,"按天核对投放、点击、消耗、询盘与转化，可指定具体方案和计划。")
add("ad_items",AD,"推广商品",ADAPTER,ad_dates+"solution plan label item product sort",
    "从方案或计划下钻至商品 ID、标题、展现、点击、询盘、线索和成交。")
add("ad_keywords",AD,"付费引流词",ADAPTER,ad_dates+"item keyword sort",
    "按商品 ID 和搜索词看曝光、点击、广告花费和转化；上游不含计划归属，不推断。")
add("ad_audience",AD,"投放人群",ADAPTER,ad_dates+"campaign_id solution_id tag audience",
    "按计划 ID 或解决方案 ID 及人群类型查曝光、点击、询盘 UV、消耗和归因转化，不能把不同标签相加。")
add("ad_regions",AD,"投放地域",ADAPTER,ad_dates+"campaign_id solution_id audience",
    "按计划和省份查看消耗、曝光、点击、支付和线索。")
add("ad_waste",AD,"有消耗无询盘",ADAPTER,ad_dates+common+"dimension min_spend sort",
    "对计划、商品或付费词按区间汇总，筛选有消耗且询盘为零的对象。未返回询盘量的记录不判为零。")
add("source_compare",FLOW,"各店流量对比","get_traffic_structure","stores period device",
    "各店对比来源、跳失率、浏览深度、新访客占比和主要引流词。来源 UV 不可去重相加。")
add("channel_compare",FLOW,"各店渠道对照","get_channel_traffic","stores date",
    "同一个统计日对照各店访客、搜索与广告流量、广告展现、点击、引导买家，只使用指定日期。")
add("traffic",FLOW,"流量来源","get_traffic_structure","period device channel",
    "按具体入口查来源、访客与占比，含搜索、推荐、站外和其他入口。")
add("traffic_keywords",FLOW,"进店搜索词","get_traffic_structure","period device keyword","按近 1、7、30 天和设备看搜索词访客。")
add("traffic_overview",FLOW,"全店流量对照","get_traffic_overview","date","当日、前一日、上周及去年同期的访客和浏览量。")
add("traffic_trend",FLOW,"访客逐日趋势","get_traffic_trend","date days","以 date 为截止日，严格截取近 7 或 30 个自然日。")
add("channel_traffic",FLOW,"搜索与广告渠道","get_channel_traffic","date","按日期对比搜索访客、广告访客、展现、点击和广告引导买家。")
add("ad_channel",FLOW,"广告流量诊断","get_ad_channel_detail","date","广告曝光、点击、CPC 与消耗。具体投放方案用 ad_plans。")
add("search_channel",FLOW,"搜索词表现","get_search_channel_detail","date keyword","进店关键词近 7 天展现、访客与环比，保留平台实际日期。")
add("recommend_channel",FLOW,"推荐渠道","get_recommend_channel_detail","date","推荐流量、点击和访客。")
add("products",ITEM,"商品概况","skill_1688_item_select_get_item_overview")
add("items",ITEM,"商品表现","skill_1688_item_select_get_item_detail","strategy item product","按商品 ID 或标题核对入选商品的展现、访客、支付、加购、推广和退款。")
add("product_search",ITEM,"店内商品搜索","tool_search_offer_by_keyword","search page","通过关键词找本店商品，返回商品 ID、标题、状态和报价。")
add("product",ITEM,"单品表现","get_item_diagnosis_context","offer","按商品 ID 查询销售、访客与异常情况。")
add("diagnosis",ITEM,"单品诊断","get_item_diagnosis_context","offer","按商品 ID 查看诊断指标和优化项，不执行修改。")
add("price",ITEM,"SKU 报价","query_offer_price","offer","仅查询商品规格和价格，不调整报价。")
add("stock",ITEM,"SKU 库存","offer_query_for_trade","offer","按 SKU 查询库存与在售数量。")
add("abnormal",ITEM,"异常商品","seller_import_abnormal_offer","days device","按设备查看重点关注商品及诊断原因。")
add("product_status",ITEM,"商品状态变化","get_product_status","date","按统计日核对商品下架、搜索降权和影响。")
for k,label in (("paid","成交金额"),("visitors","访客数"),("new","拉新买家"),("repeat","复购买家")):
    add("top_"+k,ITEM,label+"排行","seller_top_offer","days device page","包含商品 ID、标题、曝光、访客、支付、拉新及复购。")
add("metrics",BIZ,"经营指标与同行","get_core_metrics","days device","店铺核心指标、同行平均、同比及环比。")
add("trade_index",BIZ,"交易核心指标","seller_trade_code_index","days device")
add("benchmark",BIZ,"行业流量对照","get_industry_benchmark","date")
add("rank",BIZ,"行业交易排名","get_transaction_ranking","days device")
add("registered",BIZ,"已报名活动","seller_activity_registered_info","keyword")
for key,title,src in (("trade","成交与询盘","trade"),("traffic","流量和跳出率","traffic"),("users","新老买家支付","user")):
    add("daily_"+key,BIZ,title,"skill_1688_shop_daily_report_get_"+src+"_data","date")
INQUIRY="店铺询盘"
add("inquiry_compare",INQUIRY,"各店询盘人数","inquiry_data_batch_query","stores date",
    "按日期对比授权店铺的去重买家账号和平台询盘数。问人数优先使用此项，默认全部店铺，不跨店去重。")
add("inquiry_details",INQUIRY,"买家询盘明细","inquiry_data_batch_query","date",
    "按店铺和日期查每位买家的脱敏序号、首末发言时间、消息数、商品卡片、CRM 首次沟通日。不是转人工子集，不返回聊天原文和联系方式。")
add("customers",CARE,"新老客结构","get_customer_profile","period device")
add("regions",CARE,"买家地域分布","seller_customer_business_province","days page")
for k,title in (("fulfillment","履约风险"),("compliance","合规概况"),("feedback","评价分布")):
    add(k,CARE,title,"tool_shop_health_check")
HEALTH={"fulfillment":"order_risk","compliance":"shop_punish","feedback":"feedback"}
TOP={"top_paid":"payAmt","top_visitors":"uv","top_new":"payNewByrCnt","top_repeat":"itemMultiByrCnt"}
COMPARE={"ad_compare","ad_matrix","source_compare","channel_compare","inquiry_compare"}
PLAN_REPORTS={"ad_plans","ad_records","ad_solutions","ad_matrix","ad_compare"}
PLAN_TOOLS={"shop_1688_"+name for name in PLAN_REPORTS}
INQUIRY_TOOLS={"shop_1688_inquiry_compare","shop_1688_inquiry_details"}
DIRECT={k:v.provider for k,v in SPECS.items() if k=="products" or k.startswith("daily_")}
PATHS={"ad_items":"/ad/item","ad_keywords":"/ad/item/searchKeyword","ad_regions":"/ad/crowd","ad_audience":"/ad/crowd"}
def options(name):
    spec=SPECS[name]
    return dict(id=name,group=spec.group,title=spec.title,fields=spec.fields.split(),hint=spec.details)

def properties(key,day):
    spec=SPECS[key]
    def enum(*values):return {"type":"string","enum":list(values)}
    def text(desc):return {"type":"string","minLength":1,"maxLength":140,"description":desc}
    def ident(desc):return {"type":"string","pattern":"^[1-9][0-9]{0,22}$","description":desc}
    symbols={
       "stores":{"type":"array","items":text("店铺名称"),"uniqueItems":True,"minItems":1,"maxItems":6,"description":"省略时逐一比较所有已开放的店铺"},
       "date":dict(day,description="统计日或截止日，YYYY-MM-DD"),
       "start":dict(day,description="广告起始日，包含当天。与 end 一同省略时默认最近七个完整自然日"),
       "end":dict(day,description="广告结束日，包含当天，单次区间最长 31 天"),
       "solution":text("解决方案名称，按原名筛选"),"plan":text("具体计划名称，按原名筛选"),
       "category":text("平台广告产品分类"),"label":text("平台计划或方案标签"),
       "item":ident("商品 ID，纯数字字符串"),"product":text("商品标题包含的文字"),
       "keyword":text("引流词、搜索词或活动名称包含的文字"),"channel":text("流量渠道名称或渠道类别"),
       "audience":text("人群标签、地区名称或省份"),"campaign_id":ident("平台计划 ID，不能从名称推测"),
       "solution_id":ident("平台解决方案 ID"),"tag":enum("TOTAL","prov","identity_name","credit_level","tag_newbyr","shop_new_crowd","cate_kj_crowd"),
       "days":{"type":"integer","enum":[7,30]},"device":enum("ALL","PC","WIRELESS"),
       "strategy":enum("comprehensive","sales","all"),"page":{"type":"integer","minimum":1,"maximum":200,"description":"上游页码，从 1 开始"},
       "dimension":enum("plan","item","keyword"),"min_spend":{"type":"number","minimum":0,"maximum":100000000},
       "sort":enum("spend","impressions","clicks","inquiries","revenue","ctr","cpc","cpl","date")}
    props={} if key in COMPARE else {"store":text("已授权的店铺，如 1688君如、1688君梦、1688智洁")}
    required=list(props)
    for field in spec.fields.split():
        if field=="period":props["days"]={"type":"integer","enum":[1,7,30]}
        elif field=="search":props["keyword"]=symbols["keyword"];required.append("keyword")
        elif field=="offer":props["item"]=symbols["item"];required.append("item")
        else:
            props[field]=symbols[field]
            if field=="date":required.append("date")
    if key not in DIRECT:
        props.update(limit={"type":"integer","minimum":1,"maximum":50},offset={"type":"integer","minimum":0,"maximum":1000000})
    return props,required

# Known read-only Accio aliases use the same business parameters and projections
# as the browser. Never accept untrusted control metadata from tools/list.
ALIAS={}
for key,spec in SPECS.items():
    if spec.provider!=ADAPTER and key not in COMPARE and key not in DIRECT:
        ALIAS.setdefault(spec.provider,key)

def alias_fields(name):
    key=ALIAS[name]
    props,required=properties(key,dict(type="string",format="date",description="平台统计日期 YYYY-MM-DD"))
    props.pop("store")
    required=[k for k in required if k!="store"]
    if name=="seller_top_offer":props["ranking"]={"type":"string","enum":list(TOP)}
    if name=="tool_shop_health_check":
        props["section"]={"type":"string","enum":list(HEALTH)}
        required.append("section")
    if name=="get_traffic_structure":props["section"]={"type":"string","enum":["traffic","traffic_keywords"]}
    return dict(type="object",properties=props,required=required,additionalProperties=False)

AD_TOOLS={"shop_1688_"+k for k in SPECS if k.startswith("ad_")}
