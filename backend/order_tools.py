"""Order and allocation drill-downs. Ledger projections enforce row and column rights.

All calculations use integer cents; amount formatting is confined to the wire format.
"""
from collections import defaultdict
from datetime import datetime

from sqlalchemy import case, func, select

from .core import CST, day, money, need, norm, require, rights,CHANNELS
from .order_groups import order_groups,payment_groups
from .models import Allocation, Payment, Audit

ORDER_TOOLS = frozenset(("list_orders", "get_order", "receivables"))
PAYMENT_TOOLS = frozenset(("cash_summary", "list_payments", "get_payment"))
TOOLS = ORDER_TOOLS | PAYMENT_TOOLS
LINK_FILTERS = frozenset(("customer", "customer_id", "seller", "seller_id", "team", "channel",
                          "category", "product", "external_no", "order_id","online"))


def _same(a, b):
    return norm(a).casefold() == norm(b).casefold()


def _matches(o, filters, names):
    """IDs resolved by the caller take precedence over display names and aliases."""
    if "online" in filters and o.get("channel") not in (CHANNELS if filters["online"] else ("线下开发",)):
        return False
    for key, field in (("customer_id", "customer_id"), ("seller_id", "owner_id"),
                       ("team", "team"), ("channel", "channel"), ("category", "category"),
                       ("order_id", "id"), ("status", "status")):
        if filters.get(key) and filters[key] != o.get(field):
            return False
    if filters.get("seller") and not filters.get("seller_id"):
        if not _same(filters["seller"], names.get(o["owner_id"])):
            return False
    if filters.get("customer") and not filters.get("customer_id"):
        if not any(_same(filters["customer"], o[k]) for k in ("name", "unit")):
            return False
    if filters.get("external_no") and not filters.get("order_id") and not _same(filters["external_no"], o["number"]):
        return False
    if filters.get("product") and not any(x["product"] == filters["product"] for x in o.get("lines", [])):
        return False
    return True


def _page(items, filters):
    offset = filters.get("offset", 0)
    return items[offset:offset + filters.get("limit", 10)]


def _paid(s, ids, start, end):
    """Compute only per-contract balances for authorized order IDs, not receipt details.

    A receipt can be shared by salespeople. Its other allocations must not affect
    this contract's balance, even when the user cannot open the receipt itself.
    """
    balances = {}
    for pos in range(0, len(ids), 500):
        stmt = (select(Allocation.sale_id,
                       func.sum(Allocation.amount),
                       func.sum(case((Payment.posted_on >= start, Allocation.amount), else_=0)))
                .join(Payment, Payment.id == Allocation.payment_id)
                .where(Allocation.sale_id.in_(ids[pos:pos+500]), Payment.posted_on <= end)
                .group_by(Allocation.sale_id))
        for ident, total, current in s.execute(stmt):
            balances[ident] = int(total), int(current)
    return balances


def _collection_state(net, paid):
    if paid > net:
        return "超收"
    if paid == net:
        return "已结清"
    return "部分回款" if paid > 0 else "未回款"


def _order_row(o, seller, end, changes, paid, during, payment_status):
    approved = o["status"] == "已审核"
    products = defaultdict(int)
    for line in o["lines"] + [x for change in changes for x in change["lines"]]:
        products[line["product"]] += line["net"]
    delta = sum(c["amount"] for c in changes)
    net = o["amount"] + delta
    return dict(order_id=o["id"], external_no=o["number"], signed_on=o["signed_on"],
                **{k:o[k] for k in ("entered_on","entry_time","entry_type") if k in o},
                customer_id=o["customer_id"], customer_name=o["name"][:120], unit=o["unit"],
                seller=seller, team=o["team"], status=o["status"], approved=approved,
                channel=o["channel"], category=o["category"], payment_status=payment_status,
                gross_amount=money(o["amount"]+o["discount"]), discount=money(o["discount"]),
                signed_amount=money(o["amount"]), adjustments=money(delta), net_amount=money(net),
                receivable=money(max(0, net-paid)) if approved else None,
                overpaid=money(max(0, paid-net)) if approved else None,
                collected_to_date=money(paid) if approved else None,
                period_collected=money(during) if approved else None,
                products=[dict(product_type=k, net_amount=money(v)) for k,v in products.items() if v])


def _entries(s, data, start, end, filters, names):
    """First registration, not signing or resubmission. Start from the authorized daily table."""
    operator=filters.get("entry_scope")=="operator"
    who=filters.get("seller_id")
    if operator:
        need(who,"按实际录入人查单时，请指定一位可见销售。")
    # Acting for someone else never grants access to their orders.
    criteria={k:v for k,v in filters.items() if not operator or k not in ("seller","seller_id")}
    candidates=[]
    for o in data["orders"]:
        if not o.get("entered_at") or o.get("origin")=="sample" or not _matches(o,criteria,names):
            continue
        stamp=datetime.fromisoformat(o["entered_at"])
        need(stamp.tzinfo is not None,"订单的首次录入时间缺少时区，请核实记录。")
        local=stamp.astimezone(CST)
        date=local.date().isoformat()
        if start<=date<=end:
            candidates.append(o|dict(entered_on=date,entry_time=local.strftime("%H:%M:%S")))
    actors={}
    for pos in range(0,len(candidates),500):
        ids=[o["id"] for o in candidates[pos:pos+500]]
        stmt=select(Audit.target,Audit.actor_id).where(
            Audit.event=="登记订单",Audit.target.in_(ids)).order_by(Audit.at,Audit.id)
        for order_id,actor in s.execute(stmt):
            actors.setdefault(order_id,actor)
    rows=[]
    for o in candidates:
        actor=actors.get(o["id"])
        if operator and actor!=who:continue
        o["entry_type"]=("录入人未知" if not actor else
                         "本人录入" if actor==o["owner_id"] else "他人代录")
        rows.append(o)
    return sorted(rows,key=lambda o:(datetime.fromisoformat(o["entered_at"]),o["id"]),reverse=True)


def _orders(s, u, tool, data, start, end, filters, names):
    require(u, "view_orders")
    detail = tool == "get_order"
    latest = detail and not any(filters.get(k) for k in ("month", "end", "start"))
    entered=tool=="list_orders" and filters.get("date_basis")=="entered"
    need(entered or "entry_scope" not in filters,"录入人筛选仅适用于首次录单日期。")
    if entered:
        selected=_entries(s,data,start,end,filters,names)
    else:
        selected = [o for o in data["orders"] if _matches(o, filters, names) and
                    (latest or (o["signed_on"] <= end and
                                (tool != "list_orders" or o["signed_on"] >= start)))]
    if detail:
        need(len(selected)==1, "未找到当前范围内的合同", 404, "NOT_FOUND")
        if latest:
            o = selected[0]
            end = max([day(), o["signed_on"]] + [x["posted_on"] for x in o["payments"]] +
                      [x["effective_on"] for x in o["changes"]])
            start = min(o["signed_on"], end)
    ids = [o["id"] for o in selected if o["status"]=="已审核"]
    # For the latest snapshot, use the same aggregate as the order panel. This
    # also covers historical or sample receipts whose individual dates are hidden.
    totals = {} if latest else _paid(s, ids, start, end)
    counts = defaultdict(int)
    amounts = defaultdict(int)
    rows = []
    for o in selected:
        changes = [c for c in o["changes"] if c["effective_on"] <= end]
        net = o["amount"] + sum(c["amount"] for c in changes)
        approved = o["status"]=="已审核"
        paid, during = (o["paid"], o["paid"]) if latest else totals.get(o["id"], (0,0))
        state = _collection_state(net, paid) if approved else None
        if filters.get("payment_status") and filters["payment_status"] != state:
            continue
        if tool=="receivables" and (not approved or paid >= net):
            continue
        seller = names.get(o["owner_id"], "未分配")
        if detail:
            row = _order_row(o, seller, end, changes, paid, during, state)
            payments = [dict(payment_id=p["payment_id"], number=p["number"],
                             posted_on=p["posted_on"], amount=money(p["amount"]))
                        for p in o["payments"] if p.get("payment_id") and p["posted_on"] <= end]
            return dict(**row, as_of=end, payments=payments, has_payment_access="view_cash" in rights(u),
                        partial_payments=sum(p["amount"] for p in o["payments"]
                                             if p.get("payment_id") and p["posted_on"] <= end)!=paid)
        counts[o["status"]] += 1
        if approved:
            amounts["signed_amount"] += o["amount"]
            amounts["gross_amount"] += o["amount"] + o["discount"]
            amounts["discount"] += o["discount"]
            amounts["net_amount"] += net
            amounts["collected_to_date"] += paid
            amounts["period_collected"] += during
            amounts["receivable"] += max(0, net-paid)
            amounts["overpaid"] += max(0, paid-net)
        rows.append((o, seller, end, changes, paid, during, state))
    need(not detail,"未找到符合条件的合同",404,"NOT_FOUND")
    summary = {k:money(amounts[k]) for k in ("signed_amount", "gross_amount", "discount",
               "net_amount", "collected_to_date", "period_collected", "receivable", "overpaid")}
    if entered:
        summary.update(date_basis="entered",entry_scope=filters.get("entry_scope","owner"),
            entry_amount=money(sum(r[0]["amount"] for r in rows)),
            self_entered_count=sum(r[0]["entry_type"]=="本人录入" for r in rows),
            delegated_count=sum(r[0]["entry_type"]=="他人代录" for r in rows),
            unknown_operator_count=sum(r[0]["entry_type"]=="录入人未知" for r in rows))
    return dict(**summary, start=start, end=end, total=len(rows), approved_count=counts["已审核"],
                pending_count=counts["待审核"], rejected_count=counts["已退回"],
                items=[_order_row(*r) for r in _page(rows, filters)],**order_groups(rows,filters,names))


def _payment_orders(u, data, filters, names):
    # Finance-only users can see approved reference numbers. They cannot query
    # sales channels, product lines or purchase categories by inferring totals.
    grants = rights(u)
    if "view_orders" in grants:
        source = data["orders"]
    elif any(k in filters for k in ("product", "channel", "category","online")) or filters.get("group_by") in ("channel","category"):
        require(u, "view_contracts")
        extra = {o["id"]:o for o in data["contract_orders"]}
        source = [o | extra[o["id"]] for o in data["cash_orders"] if o["id"] in extra]
    else:
        source = data["cash_orders"]
    return {o["id"]:o for o in source if o["status"]=="已审核" and _matches(o, filters, names)}


def _payment_row(p, amount, shares, unassigned, scoped, orders, names):
    splits = []
    for key, part in shares.items():
        o = orders[key]
        splits.append(dict(order_id=key, external_no=o["number"], customer_name=o["name"][:140],
                           seller=names.get(o["owner_id"], "未分配"), amount=money(part)))
    return dict(payment_id=p["id"], number=p["number"], posted_on=p["posted_on"],
                payer=p["payer"], amount=money(amount), allocated=money(sum(shares.values())),
                unassigned=money(unassigned), original_id=p.get("original_id"),
                kind="收款" if p["amount"]>0 else "退款", scoped=scoped, splits=splits)


def _payments(u, tool, data, start, end, filters, names):
    require(u, "view_cash")
    detail = tool=="get_payment"
    latest = detail and not any(filters.get(k) for k in ("month", "start", "end"))
    scoped = any(k in filters for k in LINK_FILTERS)
    need(not (scoped and filters.get("kind")=="未分配"),
         "未分配流水没有合同归属，请按付款方或流水号查询")
    orders = _payment_orders(u, data, filters, names)
    received = refunded = applied = unassigned = 0
    rows = []
    for p in data["payments"]:
        if not latest and not start <= p["posted_on"] <= end:
            continue
        if filters.get("number") and not _same(filters["number"], p["number"]):
            continue
        if filters.get("payment_id") and filters["payment_id"] != p["id"]:
            continue
        if filters.get("payer") and not _same(filters["payer"], p["payer"]):
            continue
        kind = filters.get("kind")
        if (kind=="收款" and p["amount"]<0) or (kind=="退款" and p["amount"]>0):
            continue
        shares = defaultdict(int)
        for a in p["splits"]:
            if a["sale_id"] in orders:
                shares[a["sale_id"]] += a["amount"]
        if scoped and not shares:
            continue
        booked = sum(shares.values())
        # An unassigned portion belongs to the payer ledger only. A same-name
        # payer may have paid another customer's contract.
        amount = booked if scoped else p["amount"]
        residual = amount-booked
        if kind=="未分配":
            if not residual:continue
            shares.clear()
            amount, booked = residual, 0
        if amount>0:received += amount
        else:refunded -= amount
        applied += booked
        unassigned += residual
        rows.append((p, amount, shares, residual, scoped, orders, names))
    if detail:
        need(len(rows)==1, "未找到当前范围内的流水", 404, "NOT_FOUND")
        return _payment_row(*rows[0])
    summary = dict(start=start,end=end,month=end[:7],total=len(rows),scoped=scoped,
                   received=money(received),refunds=money(refunded),net_received=money(received-refunded),
                   allocated=money(applied),unassigned=money(unassigned),**payment_groups(rows,filters))
    if tool=="list_payments":
        summary["items"] = [_payment_row(*r) for r in _page(rows,filters)]
    return summary


def run(s,u,tool,args,data,start,end,scope):
    """Use only the caller's authorized ledger plus resolved IDs. Never broaden a filter."""
    need(tool in TOOLS, "未支持的查询", 404, "NOT_FOUND")
    filters = args | scope
    names={p["id"]:p["name"] for p in data["users"]}
    if tool in ORDER_TOOLS:
        return _orders(s,u,tool,data,start,end,filters,names)
    return _payments(u,tool,data,start,end,filters,names)