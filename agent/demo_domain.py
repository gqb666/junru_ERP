"""本地演示业务层。只读模拟事件，草稿仅存于本次进程，绝不写入正式台账。"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from threading import Lock
from unicodedata import normalize


_SCENARIO = Path(__file__).resolve().parents[1] / "fixtures" / "cases.json"
_OWNER = "S01"
_ZERO = Decimal("0.00")
_PRODUCTS = ("方形", "圆形", "管道", "外购")

# 模拟事件未带 customer_id。明确指定演示订单与客户之间的关系，
# 避免通过公司名自动合并。O01 和 O06 在此样本中属于同一客户。
_CUSTOMER_BY_ORDER = {
    "O01": "C01", "O02": "C02", "O03": "C03", "O04": "C04",
    "O05": "C05", "O06": "C01", "O07": "C06", "O08": "C07",
    "O09": "C08", "O10": "C09", "O11": "C10",
}


def _text(value, maximum: int) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or not value.isprintable()):
        raise ValueError("INVALID_ARGUMENT")
    return value


def _key(value: str) -> str:
    return normalize("NFKC", value).strip().casefold()


def _page(limit, offset=0) -> None:
    if type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or offset < 0:
        raise ValueError("INVALID_ARGUMENT")


def _fmt(value: Decimal) -> str:
    return format(value, ".2f")


def _rate(amount: Decimal, target: Decimal) -> str | None:
    if not target:
        return None
    return str((amount / target).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def _net(order: dict) -> Decimal:
    return sum(map(Decimal, order["products"].values()), _ZERO)


class DemoDomain:
    """固定演示范围为 S01。外层负责当前调用者身份、动作权限和审计。"""

    def __init__(self) -> None:
        sample = json.loads(_SCENARIO.read_text(encoding="utf-8"))["scenarios"]["prototype"]
        initial = sample["snapshots"]["initial"]
        self._as_of = initial["as_of"]
        self._months = frozenset(initial["months"])
        self._targets = sample["targets"]
        self._orders = {}
        self._approvals = {}
        self._customers = {"C11": "智辰工程", "C12": "海岳通风"}
        self._payments = []
        self._inquiries = []
        seen = set()
        for event in sample["events"]:
            key, kind = event["id"], event["type"]
            if key in seen:
                continue
            seen.add(key)
            if kind == "order" and event["sales_owner"] == _OWNER:
                self._orders[key] = event
                self._customers[_CUSTOMER_BY_ORDER[key]] = event["customer"]
            elif kind == "approve" and event["approved_on"] <= self._as_of:
                self._approvals[event["order_ref"]] = event["approved_on"]
            elif kind == "receipt" and event["posted_on"] <= self._as_of:
                for order_id, amount in event["allocations"].items():
                    self._payments.append((event["posted_on"], order_id, Decimal(amount)))
            elif kind == "inquiry" and event["acquired_on"] <= self._as_of:
                self._inquiries.append(event)

        self._external_numbers = {_key(o["contract_no"]) for o in self._orders.values()}
        self._lock = Lock()
        self._drafts = {}
        self._requests = {}

    def invoke(self, tool: str, args: dict) -> dict:
        actions = {
            "sales_summary": self._sales_summary,
            "inquiry_summary": self._inquiry_summary,
            "list_orders": self._list_orders,
            "get_order": self._get_order,
            "search_customers": self._search_customers,
            "create_order_draft": self._create_order_draft,
            "get_order_draft": self._get_order_draft,
        }
        if not isinstance(tool, str) or tool not in actions:
            raise ValueError("FORBIDDEN")
        if not isinstance(args, dict):
            raise ValueError("INVALID_ARGUMENT")
        try:
            return actions[tool](**args)
        except TypeError:
            # 未声明的参数和漏传的参数均不接受，也不回显用户输入。
            raise ValueError("INVALID_ARGUMENT") from None

    def _period(self, month: str) -> str:
        if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
            raise ValueError("INVALID_ARGUMENT")
        if month not in self._months:
            raise ValueError("PERIOD_NOT_AVAILABLE")
        return month

    def _paid(self, order_id: str, month: str) -> Decimal:
        return sum((v for day, ref, v in self._payments if ref == order_id and day[:7] <= month), _ZERO)

    def _sales_summary(self, month: str) -> dict:
        """截至演示快照已审数据。签约日管业绩，分配按原到账日归月。"""
        self._period(month)
        signed = [o for o in self._orders.values() if o["signed_on"][:7] == month]
        approved = [o for o in signed if o["id"] in self._approvals]
        net_sales = sum(map(_net, approved), _ZERO)
        allocated = sum((value for day, ref, value in self._payments
                         if day[:7] == month and ref in self._orders and ref in self._approvals), _ZERO)
        signed_paid = sum((self._paid(o["id"], month) for o in approved), _ZERO)
        # 期末余额含此前月份未结清的订单。先逐单取正值，再求和。
        outstanding = sum((max(_ZERO, _net(o) - self._paid(key, month))
                           for key, o in self._orders.items()
                           if key in self._approvals and o["signed_on"][:7] <= month), _ZERO)
        target = Decimal(self._targets[month]["sales"])
        budget = Decimal(self._targets[month]["cash"])
        return {
            "month": month,
            "approved_orders": len(approved),
            "pending_orders": len(signed) - len(approved),
            "net_sales": _fmt(net_sales),
            "allocated_cash": _fmt(allocated),
            "signed_month_collected": _fmt(signed_paid),
            "receivable_end": _fmt(outstanding),
            "sales_target": _fmt(target),
            "cash_budget": _fmt(budget),
            "sales_completion": _rate(net_sales, target),
            "cash_completion": _rate(allocated, budget),
        }

    def _inquiry_summary(self, month: str) -> dict:
        self._period(month)
        seen = set()
        effective = duplicates = 0
        # 样本的 person_key 是已核实自然人键。查首询时包含更早月份。
        for lead in sorted(self._inquiries, key=lambda row: (row["acquired_on"], row["id"])):
            person = lead["person_key"]
            if lead["owner"] == _OWNER and lead["acquired_on"][:7] == month:
                if person in seen:
                    duplicates += 1
                else:
                    effective += 1
            seen.add(person)
        return {
            "month": month, "inquiries": effective + duplicates, "effective": effective,
            "duplicates": duplicates, "pending": 0, "invalid": 0,
        }

    def _order_row(self, order: dict, month: str) -> dict:
        order_id = order["id"]
        approved = order_id in self._approvals
        amount = _net(order)
        collected = self._paid(order_id, month)
        return {
            "order_id": order_id,
            "external_no": order["contract_no"],
            "signed_on": order["signed_on"],
            "customer_id": _CUSTOMER_BY_ORDER[order_id],
            "customer_name": order["customer"],
            "net_amount": _fmt(amount),
            "approved": approved,
            "receivable": _fmt(max(_ZERO, amount - collected)) if approved else None,
            "collected_to_date": _fmt(collected) if approved else None,
        }

    def _list_orders(self, month: str, limit: int = 10, offset: int = 0) -> dict:
        """本月签约的全部原订单，包含未审，收款累计到本月末。"""
        self._period(month)
        _page(limit, offset)
        selected = sorted((o for o in self._orders.values() if o["signed_on"][:7] == month),
                          key=lambda o: (o["signed_on"], o["id"]), reverse=True)
        return {"total": len(selected),
                "items": [self._order_row(o, month) for o in selected[offset:offset + limit]]}

    def _get_order(self, order_id: str = "", external_no: str = "") -> dict:
        if external_no:
            order_id=next((i for i,r in self._orders.items() if r.get("contract_no")==external_no),"missing")
        """详情按演示最新快照显示，含历史签约单后续收到的尾款。"""
        order = self._orders.get(_text(order_id, 64))
        if order is None:
            raise ValueError("NOT_FOUND")
        row = self._order_row(order, self._as_of[:7])
        row["as_of"] = self._as_of
        row["products"] = [{"product_type": kind, "net_amount": amount}
                           for kind, amount in order["products"].items()]
        row["payments"] = [{"posted_on": day, "amount": _fmt(amount)}
                           for day, ref, amount in self._payments if ref == order_id]
        return row

    def _search_customers(self, query: str, limit: int = 10) -> dict:
        _page(limit)
        term = _key(_text(query, 100))
        found = [{"customer_id": cid, "display_name": name}
                 for cid, name in sorted(self._customers.items()) if term in _key(name)]
        return {"total": len(found), "items": found[:limit]}

    def _create_order_draft(self, request_id: str, customer_id: str, external_no: str,
                            signed_on: str, product_type: str, net_amount: str) -> dict:
        # 幂等比较原始业务载荷。保存结果、登记编号及更新幂等索引在同一锁内完成。
        _text(request_id, 128)
        fields = dict(customer_id=_text(customer_id, 64), external_no=_text(external_no, 100),
                      signed_on=_text(signed_on, 10), product_type=_text(product_type, 16),
                      net_amount=_text(net_amount, 19))
        with self._lock:
            old_id = self._requests.get(request_id)
            if old_id is not None:
                if fields != self._drafts[old_id]:
                    raise ValueError("CONFLICT")
                return {"draft_id": old_id, "status": "DRAFT", "replayed": True}
            if customer_id not in self._customers:
                raise ValueError("NOT_FOUND")
            try:
                valid_date = date.fromisoformat(signed_on).isoformat() == signed_on
            except ValueError:
                valid_date = False
            if not valid_date or product_type not in _PRODUCTS:
                raise ValueError("INVALID_ARGUMENT")
            self._period(signed_on[:7])
            if (not re.fullmatch(r"(0|[1-9][0-9]{0,15})\.[0-9]{2}", net_amount)
                    or Decimal(net_amount) <= 0):
                raise ValueError("INVALID_ARGUMENT")
            number = _key(external_no)
            if number in self._external_numbers:
                raise ValueError("CONFLICT")
            draft_id = f"D{len(self._drafts) + 1:06d}"
            self._drafts[draft_id] = fields
            self._external_numbers.add(number)
            self._requests[request_id] = draft_id
            return {"draft_id": draft_id, "status": "DRAFT", "replayed": False}

    def _get_order_draft(self, draft_id: str) -> dict:
        with self._lock:
            fields = self._drafts.get(_text(draft_id, 64))
            if fields is None:
                raise ValueError("NOT_FOUND")
            return {"draft_id": draft_id, "status": "DRAFT", **fields}