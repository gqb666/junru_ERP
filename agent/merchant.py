"""Single source of read-only 1688 actions for MCP, browser and the isolated server worker."""
from typing import NamedTuple
from datetime import date,timedelta
import json
import re

class Spec(NamedTuple):
    group:str
    title:str
    vendor:str
    command:str
    form:str="none"
    fixed:tuple=()

CORE="1688-shop-operate"
DAY="1688-shop-daily-report"
PRODUCT="1688-product-analysis"
TITLE="1688-item-title-optimizer"
MARKET="1688-marketing"
HEALTH="1688-shop-health-check"
CRM="1688-shop-crm-customer-filter"
REVISIONS={
    CORE:"77b2adddaa33c3c8b77f48962c9e1256f468228b",
    DAY:"195fde7da32b1d3fdda36c60baf6c86b0f2b1a03",
    PRODUCT:"461f8c4d486cf192cc4490cbf1daf6a572f7918e",
    TITLE:"1c874abb85b83a30f1e5e4b0e27165ea9b077b1a",
    MARKET:"0e31ca17402d23170f0083817ff1ae5378e4b4f5",
    HEALTH:"b8656dfbb6d957c822be6a0a6c21398f860b9e30",
    CRM:"2b73e71de4e77fd18014a9d95ae6f20b0e0e7cd8",
}
SPECS={
    "metrics":Spec("经营分析","经营指标",CORE,"get_core_metrics","period"),
    "traffic":Spec("经营分析","流量渠道",CORE,"get_traffic_structure","period"),
    "rank":Spec("经营分析","行业排名",CORE,"get_transaction_ranking","range"),
    "customers":Spec("经营分析","客群结构",CORE,"get_customer_profile","period"),
    "trade_index":Spec("经营分析","交易核心指标",HEALTH,"alibaba.1688.seller.trade.code.index","range"),
    "benchmark":Spec("经营分析","行业对标",HEALTH,"alibaba.1688.get.industry.benchmark","date"),
    "regions":Spec("经营分析","客户地域分布",HEALTH,"alibaba.1688.seller.customer.business.province","days"),
    "crm_inquiries":Spec("经营分析","CRM 当日咨询客户数",CRM,"alibaba.1688.customer.list","crm"),
    "daily_ads":Spec("店铺日报","广告日报",DAY,"get_ad_report","date"),
    "daily_trade":Spec("店铺日报","交易日报",DAY,"get_trade_data","date"),
    "daily_traffic":Spec("店铺日报","流量日报",DAY,"get_traffic_data","date"),
    "daily_users":Spec("店铺日报","用户日报",DAY,"get_user_data","date"),
    "daily_reviews":Spec("店铺日报","评价日报",DAY,"get_review_data","date"),
    "traffic_overview":Spec("流量分析","流量概览",HEALTH,"alibaba.1688.get.traffic.overview","date"),
    "traffic_trend":Spec("流量分析","逐日流量趋势",HEALTH,"alibaba.1688.get.traffic.trend","trend"),
    "channel_traffic":Spec("流量分析","渠道流量明细",HEALTH,"alibaba.1688.get.channel.traffic","date"),
    "ad_channel":Spec("流量分析","广告渠道分析",HEALTH,"alibaba.1688.get.ad.channel.detail","date"),
    "search_channel":Spec("流量分析","搜索渠道分析",HEALTH,"alibaba.1688.get.search.channel.detail","date"),
    "recommend_channel":Spec("流量分析","推荐渠道分析",HEALTH,"alibaba.1688.get.recommend.channel.detail","date"),
    "products":Spec("商品分析","商品概况",PRODUCT,"get_item_overview"),
    "abnormal":Spec("商品分析","异常商品",PRODUCT,"get_abnormal_offers","range"),
    "product":Spec("商品分析","单品分析",PRODUCT,"alibaba.1688.get.offer.data","offer"),
    "title":Spec("商品分析","标题建议",TITLE,"optimize_title","item"),
    "keywords":Spec("商品分析","商品关键词",TITLE,"get_keyword_info","item"),
    "product_search":Spec("商品分析","按关键词找商品",PRODUCT,"search_offer_by_keyword","search"),
    "competition":Spec("商品分析","同款竞争分析",PRODUCT,"get_same_offer_competition","offer"),
    "diagnosis":Spec("商品分析","单品诊断",PRODUCT,"alibaba.1688.get.item.diagnosis.context","item"),
    "improvements":Spec("商品分析","单品优化建议",PRODUCT,"get_offer_diagnosis_actions","offer"),
    "product_status":Spec("商品分析","商品状态",HEALTH,"alibaba.1688.get.product.status","date"),
    "activities":Spec("营销商机","营销活动",MARKET,"1688_enroll_activity_query","keyword"),
    "opportunities":Spec("营销商机","商机推荐",MARKET,"1688_opp_recommend","keyword"),
    "registered":Spec("营销商机","已报名活动",HEALTH,"alibaba.1688.seller.activity.registered.info"),
}
for key,label,sort in (("paid","成交","payAmt"),("visitors","访客","uv"),("new","拉新","payNewByrCnt"),("repeat","复购","itemMultiByrCnt")):
    SPECS["top_"+key]=Spec("商品榜单",label+"榜单（前 10）",HEALTH,"alibaba.1688.seller.top.offer","range",
                             ("--order_by",sort,"--page_size","10"))
for key,label,code in (("fulfillment","订单履约","order_risk"),("compliance","合规扣分","shop_punish"),("feedback","买家评价概况","feedback")):
    SPECS[key]=Spec("店铺体检",label,HEALTH,"shop_health_check","none",("--code",code))

def options(name):
    form=SPECS[name].form
    days=[1,7,30] if form=="period" else [7,30] if form in ("range","days","trend") else []
    return dict(id=name,group=SPECS[name].group,title=SPECS[name].title,days=days,
                device=form in ("period","range"),date=form in ("date","trend","crm"),
                item=form in ("offer","item"),keyword=form in ("keyword","search"),required=form=="search")

def folder(name):
    vendor=SPECS[name].vendor
    return ("shop-" if vendor==CORE else "extras/"+vendor+"-")+REVISIONS[vendor]

def argv(job):
    name=job["action"]
    op=SPECS[name]
    fields=options(name)
    result=[op.command,*op.fixed]
    if fields["date"]:
        day=date.fromisoformat(job["date"])
        if op.form=="crm":
            filters=[dict(field="last_inquiry_time",op=operator,value=value.isoformat()+" 00:00:00") for operator,value in
                     ((">=",day),("<",day+timedelta(days=1)))]
            result+=["--filters",json.dumps(filters,separators=(",",":")),"--page-size","1","--page-num","1"]
        else:result+=["--query_date",day.isoformat()]
    if fields["days"]:
        days=job.get("days",7)
        if type(days) is not int or days not in fields["days"]:raise ValueError("Invalid period")
        result+=["--days",str(days)] if op.form=="trend" else ["--date_type","RECENT_"+str(days)]
    if fields["device"]:
        device=job.get("device","ALL")
        if device not in ("PC","ALL","WIRELESS"):raise ValueError("Invalid device")
        result+=["--device","APP" if name=="abnormal" and device=="WIRELESS" else device]
    if fields["item"]:
        item=job.get("item","")
        if not re.fullmatch("[0-9]{1,23}",item):raise ValueError("Invalid product")
        result+=["--item_id" if op.form=="item" else "--offer_id",item]
    if fields["keyword"]:
        keyword=job.get("keyword","")
        if not keyword and fields["required"]:raise ValueError("Missing keyword")
        if keyword:
            if len(keyword)>50 or not keyword.isprintable() or keyword.startswith("-"):raise ValueError("Invalid keyword")
            result+=["--keyword",keyword]
        result+=["--page_size" if op.form=="search" else "--pageSize","10"]
    return result