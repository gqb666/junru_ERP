"""Inquiry, conversion and follow-up drill-downs over the same projected records as the UI."""
from collections import Counter, defaultdict
from decimal import Decimal

from .core import CHANNELS,money, need, require, rights
from .tool_scope import compact

TOOLS = frozenset(("inquiry_summary", "list_inquiries", "list_deals", "deal_queue",
                   "search_customers", "customer_followups"))
_GROUP = dict(seller="销售", team="分组", day="日期", channel="渠道", store="店铺")


def _page(rows, f):
    i = f.get("offset", 0)
    return rows[i:i + f.get("limit", 10)]


def _matches(row, f, names, channel):
    owner = row["owner_id"]
    if f.get("seller_id"):
        if f["seller_id"] != owner:
            return False
    elif f.get("seller") and compact(names.get(owner)) != compact(f["seller"]):
        return False
    if f.get("team") and f["team"] != row["team"]:
        return False
    if f.get("channel") and f["channel"] != channel:
        return False
    if f.get("customer_id"):
        return f["customer_id"] == row.get("customer_id", row["id"])
    # A name must already have resolved to a visible, unambiguous ID.
    need(not f.get("customer"), "请先选定客户档案", 409, "CONFLICT")
    return True


def _owner(row, names):
    return dict(seller=names.get(row["owner_id"], "未分配"), team=row["team"] or "未分组")


def _groups(items, f, summary):
    key = f.get("group_by")
    if not key:
        return {}
    groups = defaultdict(list)
    for item in items:
        if key == "day":
            k = item.get("date") or item["signed_on"]
            label = k
        elif key == "seller":
            k = item["_owner"]
            label = item["seller"] + " · " + item["team"]
        elif key == "store":
            k = item["channel"], item["store"]
            label = item["channel"] + " · " + (item["store"] or "未填店铺")
        else:
            k = label = item[key]
        groups[k].append((label, item))
    labels = Counter(rows[0][0] for rows in groups.values())
    output = []
    for k, rows in groups.items():
        label = rows[0][0]
        if labels[label] > 1:
            label += " · " + str(k)[-6:]
        output.append(dict(label=label, **summary([row for _, row in rows])))
    output.sort(key=lambda r: r["label"])
    return dict(group_by=key, group_total=len(output), groups=_page(output, f))


def _items(rows, f):
    return [{k:v for k,v in item.items() if k != "_owner"} for item in _page(rows, f)]


def _inquiries(u, tool, data, dates, f, names):
    require(u, "view_inquiries")
    start, end = dates["start"], dates["end"]
    grants = rights(u)
    can_convert = bool({"view_contracts", "view_orders"} & grants) or (
        u.role == "ops" and "view_slips" in grants)
    need(can_convert or "converted" not in f, "无权查询成交转化", 403, "FORBIDDEN")
    # Multiple approved sales and repeated contacts still credit just one valid lead.
    settled = {r["inquiry_id"] for source in ("contract_orders", "orders", "conversions")
               for r in data[source] if r.get("inquiry_id") and r.get("status", "已审核") == "已审核"
               and r["signed_on"] <= end}
    rows = []
    for i in data["inquiries"]:
        if not start <= i["date"] <= end or not _matches(i, f, names, i["platform"]):
            continue
        if f.get("inquiry_id") and i["id"] != f["inquiry_id"]:
            continue
        if any(k in f and compact(i.get(k)) != compact(f[k]) for k in ("store","account","status","assigned")):
            continue
        converted = i["id"] in settled if i["status"] == "有效" and can_convert else None
        if "converted" in f and converted is not f["converted"]:
            continue
        rows.append(dict(inquiry_id=i["id"], date=i["date"], account=i["account"] or None,
                         channel=i["platform"], store=i.get("store") or None, status=i["status"],
                         assigned=i["assigned"], converted=converted, _owner=i["owner_id"], **_owner(i,names)))

    def summary(records):
        totals = Counter(i["status"] for i in records)
        return dict(inquiries=len(records), effective=totals["有效"], duplicates=totals["重复"],
                    pending=totals["待核"], invalid=totals["无效"],
                    converted=sum(i["converted"] is True for i in records) if can_convert else None)

    out = dict(**dates, **summary(rows), **_groups(rows, f, summary))
    if tool == "list_inquiries":
        out.update(total=len(rows), items=_items(rows, f))
    return out


def _deals(u, tool, data, dates, f, names):
    require(u, "view_contracts")
    rows = []
    for order in data["contract_orders"]:
        if order["status"] != "已审核" or not dates["start"] <= order["signed_on"] <= dates["end"]:
            continue
        if not _matches(order, f, names, order["channel"]):
            continue
        if f.get("order_id") and order["id"] != f["order_id"]:
            continue
        if f.get("external_no") and compact(f["external_no"]) != compact(order["number"]):
            continue
        if f.get("category") and order["category"] != f["category"]:
            continue
        if "online" in f and order["channel"] not in (CHANNELS if f["online"] else ("线下开发",)):continue
        info = order["deal"]
        extra, match = info["extra"], info.get("match", {})
        review = info["review"].get("status") or "待核"
        if "store" in f and compact(f["store"]) != compact(extra.get("store")):
            continue
        if f.get("review") and f["review"] != review:
            continue
        choice = match.get("state") in ("multiple", "stale")
        status = "待选择询盘" if choice else "已核对" if match.get("verified") else "待核对"
        if f.get("status") and f["status"] != status and not (choice and f["status"] == "待核对"):
            continue
        lines = [line for line in order["lines"] if not f.get("product") or line["product"] == f["product"]]
        if f.get("product") and not lines:
            continue
        amount = sum(line["net"] for line in lines) if f.get("product") else order["amount"]
        rows.append(dict(order_id=order["id"], external_no=order["number"], customer_name=order["name"],
                         signed_on=order["signed_on"], channel=order["channel"], category=order["category"],
                         store=extra.get("store") or None, lead_on=info.get("lead_on") or None,
                         won_on=extra.get("won_on") or None, products=list(dict.fromkeys(l["product"] for l in lines)),
                         status=status, review=review, amount=money(amount), needs_choice=choice,
                         _owner=order["owner_id"], **_owner(order,names)))

    def summary(records):
        verified = sum(r["status"] == "已核对" for r in records)
        return dict(total=len(records), pending=len(records)-verified, verified=verified,
                    choices=sum(r["needs_choice"] for r in records),
                    amount=format(sum((Decimal(r["amount"]) for r in records), Decimal(0)), ".2f"),
                    first=sum(r["category"] == "首购" for r in records),
                    repeat=sum(r["category"] == "复购" for r in records))

    out = dict(**dates, **summary(rows), **_groups(rows, f, summary))
    if tool == "deal_queue":
        if not f.get("status"):
            rows = [r for r in rows if r["status"] != "已核对"]
        rows.sort(key=lambda r: not r["needs_choice"])
    return out | dict(matched=len(rows), items=_items(rows, f))


def _customers(u, tool, data, dates, f, names):
    require(u, "view_clients")
    records = {}
    timeline = tool == "customer_followups"
    term = compact(f.get("query"))
    for c in data["customers"]:
        if not _matches(c, f, names, c["source"]):
            continue
        if term and not any(term in compact(c[key]) for key in ("name", "contact")):
            continue
        if f.get("bucket") and c["bucket"] != f["bucket"]:
            continue
        if not timeline:
            if f.get("stage") and c["stage"] != f["stage"]:
                continue
            if ("month" in f or "start" in f) and not dates["start"] <= c["acquired_on"] <= dates["end"]:
                continue
        records[c["id"]] = c
    events = [e for e in data["follows"] if e["customer_id"] in records]
    if timeline:
        rows = []
        for e in events:
            if not dates["start"] <= e["date"] <= dates["end"] or f.get("stage") and e["stage"] != f["stage"]:
                continue
            c = records[e["customer_id"]]
            rows.append(dict(customer_id=c["id"], display_name=c["name"], date=e["date"],
                             stage=e["stage"], next_on=c["next_on"] or None, **_owner(c,names)))
        return dict(**dates, total=len(rows), customers=len({r["customer_id"] for r in rows}), items=_page(rows, f))
    last = {}
    for e in events:
        last[e["customer_id"]] = max(last.get(e["customer_id"], ""), e["date"])
    rows = [dict(customer_id=c["id"],display_name=c["name"],channel=c["source"],stage=c["stage"],
                 bucket=c["bucket"],acquired_on=c["acquired_on"],last_follow_on=last.get(c["id"]),
                 next_on=c["next_on"] or None, **_owner(c,names)) for c in records.values()]
    rows.sort(key=lambda x:(x["display_name"],x["customer_id"]))
    return dict(total=len(rows), items=_page(rows, f))


def run(s,u,tool,args,data,start,end,scope):
    """Accept only authorized projections and the caller's resolved filters."""
    need(tool in TOOLS,"不支持的查询",404,"NOT_FOUND")
    f = args | scope
    dates = dict(month=end[:7], start=start, end=end)
    names = {p["id"]:p["name"] for p in data["users"]}
    if tool in ("inquiry_summary","list_inquiries"):
        return _inquiries(u,tool,data,dates,f,names)
    if tool in ("deal_queue","list_deals"):
        return _deals(u,tool,data,dates,f,names)
    return _customers(u,tool,data,dates,f,names)