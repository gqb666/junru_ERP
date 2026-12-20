"""Group complete filtered ledgers before paging. A mixed receipt can span multiple groups."""
from collections import defaultdict,Counter
from .core import money

LABELS=dict(seller="销售",team="分组",customer="客户",channel="渠道",day="日期",month="月份",category="购买类型",
            payer="付款方",payment_status="回款状态",status="审核状态")


def _key(group,o,dt,names):
    if group=="day":return dt,dt
    if group=="month":return dt[:7],dt[:7]
    if group=="seller":return o["owner_id"],names.get(o["owner_id"],"未分配")
    if group=="customer":return o["customer_id"],o["name"]
    value=o[group] or "未填写"
    return value,value


def _page(group,filters,labels,totals,rank,counts):
    duplicates=Counter(labels.values())
    keys=sorted(totals,key=lambda k:(-totals[k][rank],labels[k],k))
    if group in ("day","month"):keys.sort()
    start=filters.get("offset",0)
    result=[]
    for key in keys[start:start+filters.get("limit",10)]:
        label=labels[key]+(" · "+str(key)[-6:] if duplicates[labels[key]]>1 else "")
        result.append(dict(label=label,**{k:(n if k in counts else money(n)) for k,n in totals[key].items()}))
    return dict(group_by=group,group_total=len(keys),groups=result)


def order_groups(rows,filters,names):
    group=filters.get("group_by")
    if not group:return {}
    labels={}
    totals=defaultdict(Counter)
    for o,seller,end,changes,paid,during,state in rows:
        if group=="payment_status":key=label=state or "未审核"
        else:key,label=_key(group,o,o.get("entered_on",o["signed_on"]),names)
        labels[key]=label
        approved=o["status"]=="已审核"
        net=o["amount"]+sum(c["amount"] for c in changes)
        agg=totals[key]
        agg["total"]+=1
        agg["approved_count"]+=int(approved)
        agg["net_amount"]+=net if approved else 0
        agg["collected_to_date"]+=paid if approved else 0
        agg["receivable"]+=max(0,net-paid) if approved else 0
    return _page(group,filters,labels,totals,"net_amount",{"total","approved_count"})


def payment_groups(rows,filters):
    group=filters.get("group_by")
    if not group:return {}
    labels={}
    totals=defaultdict(Counter)
    for p,amount,shares,residual,scoped,orders,names in rows:
        by_receipt=Counter()
        keys=[]
        if group=="payer":keys=[(p["payer"],p["payer"] or "未填写",amount)]
        elif group in ("month","day"):
            key,label=_key(group,None,p["posted_on"],names)
            keys=[(key,label,amount)]
        else:
            for oid,part in shares.items():
                key,label=_key(group,orders[oid],p["posted_on"],names)
                keys.append((key,label,part))
            if residual:keys.append(("#unallocated","未分配款",residual))
        for key,label,part in keys:
            by_receipt[key]+=part
            labels[key]=label
        for key,value in by_receipt.items():
            agg=totals[key]
            agg["total"]+=1
            agg["received"]+=max(0,value)
            agg["refunds"]+=max(0,-value)
            agg["net_received"]+=value
    return _page(group,filters,labels,totals,"net_received",{"total"})
