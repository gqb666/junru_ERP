"""Shared authorized tabular projections for native Excel, charts and MCP.
Currency in domain records is integer fen. This boundary converts it exactly once.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from .core import (ROLES, rights, need, Rule, access, txt, period, CST, require)
from . import reports, operations, admin, assistant, slips, permissions

TITLES={
    "connections":"平台连接",
    "ad_sources":"广告来源明细","online_sources":"线上来源明细",
    "inquiries":"运营询盘","clients":"客户跟进","follows":"跟进明细","daily":"每日下单登记","details":"汇总明细表",
    "manager":"艾总汇总表","contracts":"已审合同","slips":"销售群报单","approval":"订单审核",
    "cash":"财务回款","cash_balance":"待分配余额核对","cash_pool":"跨月待分配","allocations":"合同分配","changes":"合同调整","plans":"销售目标","budgets":"客户预算",
    "insights":"经营总览","channels":"渠道业绩","drafts":"录入草稿","ads":"广告监测表","ad_plan":"广告计划",
    "ad_stages":"投放阶段","ad_tools":"分工具消耗","ad_stores":"店铺投放","online":"店铺线上分析","online_seller":"销售转化",
    "online_week":"周转化","online_trend":"同期与趋势","online_compare":"同比与环比","online_gaps":"线上数据待补项","products":"产品销售",
    "audit":"操作记录","models":"模型配置","staff":"部门与成员","permissions":"角色权限","assistant_access":"助手权限",
    "skills":"技能库","agents":"MCP 接入","chat":"我的业务聊天","files":"我的文件","stores":"1688 店铺"
}
BASE={"follows":"clients","allocations":"cash","cash_balance":"cash","cash_pool":"cash","changes":"daily","products":"daily","channels":"insights",
      **{t:"ads" for t in TITLES if t.startswith("ad_")},**{t:"online" for t in TITLES if t.startswith("online_")}}
BUNDLES={"sales":["daily","products","changes","details","manager"],"clients":["clients","follows"],
         "deals":["contracts","slips"],"cash":["cash","allocations","cash_balance","cash_pool"],"plans":["plans","budgets"],
         "insights":["insights","channels"],"ads":["ads","ad_stages","ad_tools","ad_stores","ad_plan","ad_sources"],
         "online":["online","online_seller","online_week","online_trend","online_compare","online_gaps","online_sources"]}
ADMIN={"connections","models","permissions","staff","assistant_access","audit"}
FEATURE={"skills":"library","chat":"chat","agents":"external","files":"files","stores":"shop"}
MONEY="¥"
@dataclass
class Table:
    key:str
    title:str
    columns:list
    rows:list
    formats:list
    roles:list

def table(key,spec,rows,title=""):
    # field/label pairs use a type prefix on numeric columns and a suffix for privacy.
    cols=[c.split(":",1) for c in spec.split()]
    names=[f.lstrip("¥%#~") for f,label in cols]
    formats=[f[0] if f[0] in "¥%#" else "s" for f,label in cols]
    def cell(r,n,fmt):
        x=r.get(n)
        if x is None or x=="":return None
        if fmt=="¥":return float(Decimal(str(x))/100)
        if fmt in ("#","%"):return float(x) if not isinstance(x,int) else x
        return str(x)
    return Table(key,title or TITLES[key],[label for f,label in cols],
                 [[cell(r,n,fmt) for n,fmt in zip(names,formats)] for r in rows],formats,
                 [label if f.startswith("~") else "" for f,label in cols])

AD_FIELDS="¥spend:广告消耗 #clicks:点击次数 ¥cpc:点击成本 #leads:广告询盘量 %ctr:询盘转化率 ¥lead_cost:广告询盘成本"
AD_PLAN="#target:目标询盘 %completion:询盘完成率 ¥budget:预算广告费 %variance:预算偏差率 ¥unit_goal:计划询盘成本 ¥cost_gap:成本偏差 ¥platform_fee:平台基础费"
AD_META="¥ad_discount:广告减免 ¥platform_discount:平台减免 #phone_leads:电话分配 #wangwang_leads:旺旺询盘"
INQUIRY="#inquiries:线上询盘 #effective:有效询盘 #duplicates:重复询盘 #invalid:无效询盘 #pending:待核询盘 %invalid_rate:无效率 #phones:已获电话 %phone_rate:留电率"
DEALS="#orders:已审订单 #first:首购单数 #repeat:复购单数 #unclassified:待分类 ¥sales:成交金额 ¥new_sales:首购金额 ¥profit:预估毛利 ¥new_profit:首购预估毛利 #missing_margin:缺利润率记录"
COSTS="#target:目标询盘 #phone_leads:电话分配 #wangwang_leads:旺旺询盘 #platform_count:平台信息量 %progress:询盘完成率 ¥budget:广告预算 ¥spend:广告消耗 %budget_gap:预算偏差率 ¥platform_fee:平台基础费 ¥net_cost:减免后总费用 ¥ad_cost:平台广告询盘成本 ¥full_cost:含平台费询盘成本"
STATS="¥sales:当月业绩 #approved:已审笔数 #pending:待审笔数 ¥cash:到账分配 ¥signed_collected:本月签约已收 ¥due:期末未收 ¥target:目标 ¥sales_budget:销售预算 ¥cash_budget:回款预算 #inquiries:总询盘 #effective:有效询盘 ¥signed:签约净额 ¥changes:当月调整"
def can_table(u,k):
    if k not in TITLES:return False
    if k in ADMIN:return "admin" in rights(u)
    if k in FEATURE:
        from . import ai_access
        return FEATURE[k] in ai_access.flags(u)
    return access(u).get(BASE.get(k,k),"hidden")!="hidden"

def business(s,u,keys,month,filters=None):
    period(month)
    f=filters or {}
    need(keys and all(can_table(u,k) for k in keys),"无权查看或导出所选表",403,"FORBIDDEN")
    d=reports.get_view(s,u,month,f.get("owner",""),f.get("team",""),f.get("channel",""))
    display={x["id"]:x["name"] for x in d["users"]}
    clients={x["id"]:x["name"] for x in d["customer_refs"]+d["customers"]}
    contracts={o["id"]:o["number"] for o in d["cash_orders"]}
    def person(x):return display.get(x,"未分配")
    def named(x):return x|{"seller":person(x.get("owner_id")),"client":clients.get(x.get("customer_id"),"")}
    def matched(x):
        return all(not f.get(k) or f[k]==x.get(field) for k,field in
                   (("owner","owner_id"),("team","team"),("channel","channel"),("customer_id","customer_id"),("order_id","id")))
    def in_month(x):return str(x or "")[:7]==month
    op={}
    if any(BASE.get(k,k) in ("ads","online") for k in keys):
        op=operations.snapshot(s,u,d,month,f.get("store",""),f.get("tool",""),f.get("owner",""))
    def build(key):
        def make(spec,values):return table(key,spec,values)
        if key in ("daily","approval","contracts","products","changes"):
            kind={"approval":"review_orders","contracts":"contract_orders"}.get(key,"orders")
            orders=[o for o in d[kind] if matched(o) and (not f.get("status") or o["status"]==f["status"])]
            if key=="changes":
                return make("date:生效日 ~number:合同号 ~seller:销售 ¥delta:调整金额 ~reason:调整原因",
                            (dict(date=a["effective_on"],number=o["number"],seller=person(o["owner_id"]),delta=a["amount"],reason=a["reason"])
                             for o in orders for a in o["changes"] if in_month(a["effective_on"])))
            subset=[named(o) for o in orders if in_month(o["signed_on"])]
            spec="signed_on:签约日 ~number:合同号 ~name:客户 ~seller:销售 ~team:分组 channel:渠道 category:购买类型 status:状态 ¥amount:签约净额"
            if key=="contracts":
                return make(spec+" ~store:店铺 lead_on:获取日 won_on:成交日 ~address:项目地址 ~client_type:客户类别 %margin:预估利润率 ¥estimated_gross:预估毛利 verified:运营核对",
                 (o|o["deal"]["extra"]|dict(lead_on=o["deal"]["lead_on"],estimated_gross=o["deal"]["estimated_gross"],
                  margin=float(o["deal"]["extra"]["rate"])/100 if o["deal"]["extra"].get("rate") is not None else None,
                  verified="已核对" if o["deal"].get("match",{}).get("verified") else "待核对") for o in subset))
            if key=="products":
                counts=Counter();signed=Counter();changes=Counter()
                for order in orders:
                    if order["status"]!="已审核":continue
                    if in_month(order["signed_on"]):
                        for line in order["lines"]:
                            counts[line["product"]]+=1
                            signed[line["product"]]+=line["net"]
                    for adj in order["changes"]:
                        if not in_month(adj["effective_on"]):continue
                        for line in adj["lines"]:
                            if line["net"]:changes[line["product"]]+=line["net"]
                return make("product:产品 #lines:签约明细行数 ¥signed:签约净额 ¥changes:当月调整 ¥net:当月业绩",
                    [dict(product=p,lines=counts[p],signed=signed[p],changes=changes[p],net=signed[p]+changes[p])
                     for p in sorted(set(signed)|set(changes))])
            return make(spec+" ¥discount:优惠 ¥paid_end:期末已收 ¥due_end:期末未收 ~review_note:审核说明",subset)
        if key=="inquiries":
            return make("date:获取日期 ~account:用户ID platform:获取平台 ~store:店铺 ~team:分组 ~seller:跟进人员 ~phone_mask:联系电话（脱敏） status:状态 assigned:接收情况",
                        (named(i) for i in d["inquiries"] if in_month(i["date"]) and matched(i|{"channel":i["platform"]})))
        if key=="clients":
            return make("~name:客户 ~seller:销售 ~team:分组 stage:跟进阶段 bucket:预算类别 acquired_on:获取日期 next_on:下次跟进 ~phone_mask:联系电话（脱敏）",
                        (named(c) for c in d["customers"] if matched(c|{"customer_id":c["id"]})))
        if key=="follows":
            return make("date:日期 ~client:客户 ~seller:跟进人员 stage:阶段 ~content:跟进记录",
                    (named(x|dict(owner_id=x["actor_id"])) for x in d["follows"] if in_month(x["date"]) and
                     (not f.get("customer_id") or f["customer_id"]==x["customer_id"])))
        if key=="slips":
            return make("placed_on:落单日期 lead_on:获取日期 ~name:客户 ~seller:销售 ~number:单号 channel:获客渠道 ~store:店铺 category:购买类型 ~product:采购产品 ¥amount:成交金额 ¥gross:预估毛利 status:状态",
                        (named(v["row"])|{n:v[n] for n in ("amount","gross","status")} for v in slips.view(s,u)
                         if in_month(v["row"]["placed_on"]) and matched(v["row"])))
        if key=="cash_balance":
            return make("month:统计月 ¥opening:期初待分配 ¥movement:本月净变动 ¥closing:月末待分配 #closing_count:月末笔数 ¥current:当前待分配 #current_count:当前笔数",
                        [d["cash_balance"]])
        if key=="cash_pool":
            return make("posted_on:原到账日期 ~number:流水号 ~payer:付款方 ¥opening_available:期初待分配 ¥unassigned_change:本月净变动 ¥closing_available:月末待分配 ¥available:当前待分配",
                        (p for p in d["payments"] if not p["original_id"] and
                         (p["available"]>0 or p["opening_available"]>0 or p["closing_available"]>0)))
        if key in ("cash","allocations"):
            rows=[p for p in d["payments"] if in_month(p["posted_on"])]
            if key=="allocations":
                return make("posted_on:到账日期 ~number:流水号 ~contract:合同号 ¥net:分配金额",
                            (p|dict(contract=contracts.get(a["sale_id"]),net=a["amount"]) for p in rows for a in p["splits"]))
            return make("posted_on:到账日期 ~number:流水号 ~payer:付款人 ¥amount:到账净额 ¥assigned:分配净额 ¥available:当前可分配余额 ~note:备注",
                         (p|dict(assigned=sum(a["amount"] for a in p["splits"])) for p in rows))
        if key in ("details","manager","insights","channels"):
            values=d[{"details":"details","manager":"people","insights":"trend","channels":"channels"}[key]]
            first={"details":"~client:客户 ~seller:销售","manager":"~seller:销售 ~team:分组","insights":"month:月份","channels":"channel:渠道"}[key]
            if key=="details" and f.get("customer_id"):
                values=[r for r in values if r["customer_id"]==f["customer_id"]]
            return make(first+" "+STATS,(named(r)|{"signed":r["sales"]-r["changes"]} for r in values))
        if key=="plans":
            return make("month:月份 ~seller:销售 ¥target:销售目标", (named(x) for x in d["goals"] if x["month"]==month and matched(x)))
        if key=="budgets":
            return make("month:月份 ~client:客户 ~seller:销售 bucket:类别 ¥sales:销售预算 ¥cash:回款预算",
                        (named(x) for x in d["budgets"] if x["month"]==month and matched(x)))
        if key=="drafts":
            return make("created_at:创建时间 kind:类型 #count:条数 origin:来源 status:状态",assistant.pending(s,u))
        if BASE.get(key,key)=="ads":
            name,spec={"ads":("rows","start:开始日期 end:结束日期 ~store:投放来源 ~tool:工具 "+AD_FIELDS+" ~note:备注"),
             "ad_plan":("plans","month:月份 ~store:店铺 #target:目标询盘 ¥budget:预算广告费 ¥unit_goal:计划询盘成本 ¥platform_fee:平台基础费 "+AD_META+" ~note:备注"),
             "ad_sources":("breakdown","~store:店铺 ~source:投放来源 "+AD_FIELDS),
             "ad_stages":("stages","start:开始日期 end:结束日期 ~store:投放来源 "+AD_FIELDS),
             "ad_tools":("tools","~tool:投放工具 "+AD_FIELDS),
             "ad_stores":("stores","~store:店铺 "+AD_FIELDS+" "+AD_PLAN)}[key]
            return make(spec,op["ad_monitor"][name])
        if BASE.get(key,key)=="online":
            report=op["online"];src=report["sources"]
            if key=="online_gaps":return make("~store:店铺 issue:待补项 effect:影响 next:建议操作",report["gaps"])
            name,first={"online":("stores","~label:店铺"),"online_seller":("sellers","~label:销售"),
                        "online_sources":("breakdown","~store:店铺 ~label:投放来源"),
                        "online_week":("weeks","label:周次"),"online_trend":("trend","label:月份"),
                        "online_compare":("comparisons","label:对比 base_month:基期")}[key]
            spec=[INQUIRY] if src["inquiries"] else []
            if src["contracts"]:spec.append(DEALS)
            if src["contracts"] and src["inquiries"]:spec.append("#converted:同月成交人数 %customer_rate:同月询盘转化率 %conversion:首购单数与有效询盘比 %order_rate:总单数与有效询盘比")
            if src["ads"] and name=="breakdown":
                spec.append("¥spend:广告消耗")
                if src["inquiries"]:spec.append("¥effective_cost:有效询盘成本")
            if src["ads"] and name not in ("sellers","weeks","breakdown"):
                spec.append(COSTS)
                if src["inquiries"]:spec.append("¥effective_cost:有效询盘成本")
                if src["contracts"]:spec.append("#new_roi:首购ROI #roi:总ROI #store_roi:未减免平台ROI")
            values=report[name]
            if name=="comparisons":spec=[" ".join("%"+x[1:] for x in " ".join(spec).split())]
            if name=="trend":values=[x if x["has_data"] else dict(label=x["label"]) for x in values]
            return make(" ".join([first,*spec]),values)
        return settings_table(s,u,key,d)
    return [build(k) for k in keys]

def settings_table(s,u,key,view):
    from . import skills, ai_access, gateway
    if key=="staff":
        dept=departments(s)
        return table(key,"~name:成员 role:角色 ~team:分组 dept:部门 state:状态",
            (dict(x,role=ROLES[x["role"]],dept=dept.get(x["department_id"]),state="启用" if x["enabled"] else "停用")
             for x in view["users"]))
    if key=="audit":
        users={x["id"]:x["name"] for x in view["users"]}
        return table(key,"at:时间 ~person:操作人 event:操作 ~detail:说明",
                    (x|{"person":users.get(x["actor_id"],"系统")} for x in admin.settings(s,u)["audit"]))
    if key=="models":
        return table(key,"name:服务名称 model:模型名称 enabled:服务状态 vision:图片识别",
                     (dict(name=p["name"],model=m,enabled="启用" if p["enabled"] else "停用",vision="支持" if p["vision"] else "未启用")
                       for p in admin.settings(s,u)["providers"] for m in p["models"]))
    if key=="agents":
        return table(key,"id:工具 title:名称 mode:权限 description:说明",
                     (a|dict(mode=a.get("mode","草稿" if a["draft"] else "查询")) for a in gateway.capabilities(u)))
    if key=="skills":
        model,_=admin.effective(s,u)
        return table(key,"name:技能 description:功能 status:状态 ~author:作者 #version:版本",
                     skills.visible(u,ai_access.flags(u,model),skills.catalog(s)))
    if key in ("permissions","assistant_access"):
        p=permissions.editor(u) if key=="permissions" else ai_access.editor(s,u,skills.catalog(s))
        titles={x["id"]:x["title"] for x in p["tables" if key=="permissions" else "features"]}
        labels={**permissions.LEVELS,True:"允许",False:"禁止"}
        rows=[dict(scope="角色",role=ROLES[r],key=titles[k],value=labels[v]) for r,grants in p["roles"].items() for k,v in grants.items()]
        users={x["id"]:x["name"] for x in view["users"]}
        rows.extend(dict(scope="成员覆盖",role=users.get(r,"已停用"),key=titles[k],value=labels[v])
                    for r,grants in p.get("users",{}).items() for k,v in grants.items())
        return table(key,"scope:范围 ~role:角色或成员 key:项目 value:权限",rows)
    if key=="files":
        from .artifacts import listing
        return table(key,"~name:文件名 kind:格式 #size:字节 created:创建时间",listing(u))
    if key=="connections":
        from . import commerce
        info=commerce.public_status()
        def detail(row):
            b=row.get("binding")
            state="未绑定" if not b else "需核对" if b.get("stale") or info["expired"] else "已绑定"
            return dict(store=row["store"],status=state,
                        access=("已授权角色" if b.get("shared") else "未共享") if state=="已绑定" else "",
                        updated=b["updated"] if b else "")
        return table(key,"~store:店铺 status:状态 access:权限范围 updated:变更时间",map(detail,info["shops"]))
    if key=="stores":
        from .cloud import visible_stores
        return table(key,"~store:店铺 status:授权状态 updated:更新时间",visible_stores(u))
    raise Rule("该表需要单独导出")

def departments(s):
    from sqlalchemy import select
    from .models import Department
    return dict(s.execute(select(Department.id,Department.name)).all())

def visible_bundle(u,module):
    candidates=BUNDLES.get(module,[module])
    return [k for k in candidates if can_table(u,k)]

def export_tables(s,u,request,d):
    from . import chat
    from .core import only
    only(d,("module","month","owner","team","channel","store","thread_id","table"))
    module=txt(d.get("module"),"模块",32)
    m=period(d.get("month"))
    if module in ("chat","agent1688"):
        threads=chat.history(s,request,shop=module=="agent1688")["threads"]
        tid=d.get("thread_id")
        need(tid and any(t["id"]==tid for t in threads),"请选择一个有记录的会话")
        return [table("chat","month:统计月 ~question:提问 ~answer:答复 skill:技能",
                    (msg for t in threads if t["id"]==tid for msg in t["messages"]))]
    keys=visible_bundle(u,module)
    if d.get("table"):
        need(d["table"] in keys,"无权导出该表",403,"FORBIDDEN")
        keys=[d["table"]]
    need(keys,"无权导出此模块",403,"FORBIDDEN")
    f={k:txt(d.get(k),"筛选值",80,False) for k in ("owner","team","channel","store")}
    return business(s,u,keys,m,f)

def private_role(label):
    if label in ("备注","审核说明","说明","调整原因","联系电话（脱敏）","跟进记录","项目地址","客户类别"):return "省略"
    return {"销售":"销售","跟进人员":"销售","客户":"客户","合同号":"合同","单号":"合同","店铺":"店铺","投放来源":"店铺","分组":"分组",
            "付款人":"付款方","流水号":"流水","用户ID":"账号","工具":"广告工具","投放工具":"广告工具","采购产品":"产品"}.get(label)