"""Sales measurements follow the same signing, change and allocation dates as reports."""
from collections import Counter,defaultdict
from .core import access,money,ratio,need,rights
from .order_tools import _matches,_page
from .reports import month_end


def summary(u,raw,start,end,f):
    levels=access(u)
    grants=rights(u)
    group=f.get("group_by")
    personnel=f.get("by_person") or group=="seller"
    if personnel:
        need(levels["manager"]!="hidden","需要人员汇总权限",403,"FORBIDDEN")
    if group=="customer":
        need("view_orders" in grants or levels["details"]!="hidden","需要客户汇总权限",403,"FORBIDDEN")
    names={r["id"]:r["name"] for r in raw["users"]}
    teams={r["id"]:r["team"] for r in raw["users"]}
    with_target=(start.endswith("-01") and end==month_end(end[:7]) and not any(
        f.get(k) for k in ("customer_id","channel","product","order_id","category")) and "online" not in f)
    targets={}
    budget=None
    if with_target:
        for b in raw["goals"]+raw["budgets"]:
            k=b["owner_id"]
            if not start[:7]<=b["month"]<=end[:7]:continue
            if f.get("seller_id") and f["seller_id"]!=k:continue
            if f.get("team") and f["team"]!=teams.get(k):continue
            if "target" in b:targets[k]=targets.get(k,0)+b["target"]
            elif b["cash"] is not None:budget=(budget or 0)+b["cash"]
    target=sum(targets.values()) if targets else None
    stats=Counter()
    amounts=defaultdict(int)
    labels={}
    totals=defaultdict(int)
    contracts=defaultdict(set)

    def post(o,dt,amount,lines):
        who=o["owner_id"]
        stats["net"]+=amount
        amounts[who]+=amount
        if not group:return
        if group=="product":
            for line in lines:
                k=line["product"]
                labels[k]=k
                totals[k]+=line["net"]
                contracts[k].add(o["id"])
            return
        if group=="seller":
            key,label=who,names.get(who,"未分配")
        elif group=="customer":
            key,label=o["customer_id"],o["name"]
        else:
            key=label={"day":dt,"month":dt[:7],"channel":o["channel"],"team":o["team"]}[group] or "未分组"
        labels[key]=label
        totals[key]+=amount
        contracts[key].add(o["id"])

    for o in raw["orders"]:
        if not _matches(o,f,names):continue
        signed=o["signed_on"]
        inside=start<=signed<=end
        if inside:stats[o["status"]]+=1
        if o["status"]!="已审核":continue
        paid=0
        for a in o["payments"]:
            if a["posted_on"]<=end:
                paid+=a["amount"]
                if start<=a["posted_on"]:stats["cash"]+=a["amount"]
        if inside:
            post(o,signed,o["amount"],o["lines"])
            stats["collected"]+=paid
        net=o["amount"]
        for change in o["changes"]:
            date=change["effective_on"]
            if date>end:continue
            net+=change["amount"]
            if date>=start:
                stats["adjustments"]+=change["amount"]
                post(o,date,change["amount"],change["lines"])
        if signed<=end:stats["due"]+=max(0,net-paid)

    out=dict(start=start,end=end,month=end[:7],approved_orders=stats["已审核"],
        pending_orders=stats["待审核"],rejected_orders=stats["已退回"],
        net_sales=money(stats["net"]),adjustments=money(stats["adjustments"]),
        allocated_cash=money(stats["cash"]),signed_month_collected=money(stats["collected"]),
        receivable_end=money(stats["due"]),sales_target=money(target),cash_budget=money(budget),
        sales_completion=ratio(stats["net"],target),cash_completion=ratio(stats["cash"],budget))
    if f.get("by_person"):
        keys=sorted(set(amounts)|set(targets),key=lambda k:(-amounts[k],k))
        out["people"]=[dict(name=names.get(k,"未分配"),sales=money(amounts[k]),target=money(targets.get(k))) for k in keys[:200]]
    if group:
        duplicates=Counter(labels.values())
        keys=sorted(labels,key=(lambda k:k) if group in ("day","month") else lambda k:(-totals[k],labels[k],k))
        out.update(group_by=group,group_total=len(keys),groups=[
            dict(label=labels[k]+(" · "+str(k)[-6:] if duplicates[labels[k]]>1 else ""),
                 sales=money(totals[k]),contracts=len(contracts[k])) for k in _page(keys,f)])
    return out