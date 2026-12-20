"""Contract and receipt drill-down schemas shared by the MCP and API transports."""


def register(add, obj, text, nullable, array, ident, day, month, money, num, limit, order, product, common):
    page = dict(limit=limit, offset={**num, "maximum": 1000000, "default": 0})
    flag = {"type": "boolean"}
    status = {"type": "string", "enum": ["已审核", "待审核", "已退回"]}
    payment_status = {"type": "string", "enum": ["未回款", "部分回款", "已结清", "超收"]}
    kind = {"type": "string", "enum": ["收款", "退款", "未分配"]}
    orders = dict(common, status=status, payment_status=payment_status)
    cash = dict(common, payer=text(140), number=text(100), payment_id=ident, kind=kind)
    period = dict(start=day, end=day)
    dimensions=["seller","team","customer","channel","day","month","category"]
    order_group=dict(group_by={"type":"string","enum":dimensions+["status","payment_status"]})
    cash_group=dict(group_by={"type":"string","enum":dimensions+["payer"]})
    grouped_orders=dict(**order_group,group_total=num,groups=array(obj(dict(label=text(180),total=num,
        approved_count=num,net_amount=money,collected_to_date=money,receivable=money))))
    grouped_cash=dict(**cash_group,group_total=num,groups=array(obj(dict(label=text(180),total=num,
        received=money,refunds=money,net_received=money))))

    def params(fields, one_of=()):
        schema = obj(fields, fields)
        if one_of:
            schema["oneOf"] = [{"required": [key]} for key in one_of]
        return schema

    products = array(obj(dict(product_type=product, net_amount=money)), 500)
    attributes = dict(status=status, seller=text(60), team=text(48), unit=text(140),
                      channel=text(48), category=text(8), payment_status=nullable(payment_status),
                      gross_amount=money, discount=money, signed_amount=money, adjustments=money,
                      period_collected=nullable(money), overpaid=nullable(money))
    totals = dict(**period, approved_count=num, pending_count=num, rejected_count=num,
                  gross_amount=money, discount=money, signed_amount=money, net_amount=money,
                  collected_to_date=money, period_collected=money, receivable=money, overpaid=money)
    # The isolated CLI demo only provides the original list/detail fields.
    basis = dict(type="string",enum=["signed","entered"],
                 description="signed 按合同签约日；entered 按首次录单时间（北京时间），含代录，排除内置样例。")
    perspective = dict(type="string",enum=["owner","operator"],
                 description="仅录单时使用。owner 查销售名下（默认），operator 查该销售本人实际录入的可见订单。")
    entry_fields = dict(entered_on=day, entry_time=text(8),
                        entry_type=dict(type="string",enum=["本人录入","他人代录","录入人未知"]))
    item = obj(dict(**order, **attributes, products=products,**entry_fields), [*attributes, "products",*entry_fields])
    entry_totals = dict(date_basis=basis, entry_scope=perspective, entry_amount=money,
                        self_entered_count=num, delegated_count=num, unknown_operator_count=num)
    order_page = obj(dict(**totals, total=num, items=array(item),**grouped_orders,**entry_totals),
                     [*grouped_orders,*entry_totals])
    payments = array(obj(dict(payment_id=ident, number=text(100), posted_on=day, amount=money),
                         ["payment_id", "number"]), 1000)
    detail = obj(dict(**order, **attributes, as_of=day, products=products, payments=payments,
                      has_payment_access=flag, partial_payments=flag),
                 [*attributes, "has_payment_access", "partial_payments"])
    add("list_orders",
        "查订单或录单记录。问录单、录入或登记用 date_basis=entered，问签约用 signed（默认）。"
        "录单按首次登记时间，entry_amount 含全部匹配状态，默认按归属销售列本人录入和代录。"
        "一次已返回已审核、待审核和已退回笔数，状态未限定时不用逐项复查。"
        "signed_amount 仅计已审原签约净额，net_amount 含截止日调整，collected_to_date 为该批合同累计已收。"
        "产品筛选按包含该产品的整单计算。金额单位元。",
        params(orders | page | order_group | dict(date_basis=basis,entry_scope=perspective)), order_page)
    add("receivables",
        "截至 end 或指定月末仍未收清的已审合同，含以前月份签约的合同。可按客户、销售、组、渠道、合同、产品筛选。"
        "receivable 为未收余额，period_collected 为查询期内分配给这些合同的净回款。金额单位元。",
        params(orders | page | order_group), order_page)
    add("get_order",
        "用 order_id 或合同编号 external_no 二选一查合同、产品、调整及可见的每笔回款。"
        "不指定日期时取最新快照，指定 end 或 month 时计算截至该日或月末的余额。金额单位元。",
        params(orders, ("order_id", "external_no")), detail)

    split = obj(dict(order_id=ident, external_no=text(100), customer_name=text(140),
                     seller=text(60), amount=money))
    receipt = obj(dict(payment_id=ident, number=text(100), posted_on=day,
                       kind={"type": "string", "enum": ["收款", "退款"]},
                       payer=text(140), amount=money, allocated=money, unassigned=money,
                       scoped=flag, original_id=nullable(ident), splits=array(split, 1000)))
    summary = dict(month=month, received=money, refunds=money, net_received=money,
                   allocated=money, unassigned=money, scoped=flag, total=num, **period)
    explanation = (
        "按实际到账日，退款在退款日冲减。按客户、合同、销售、组、渠道、产品或首复购筛选时，"
        "scoped=true，仅统计匹配合同的分摊份额，不能把未分配款归到某个客户。"
        "payer 精确筛选付款方原始流水，与 customer 客户合同分摊不同。按销售或客户分组时按分摊金额统计，笔数不能跨组合计。金额单位元。"
    )
    add("cash_summary", "查询回款汇总，refunds 为退款绝对值。" + explanation,
        params(cash | page | cash_group), obj(summary|grouped_cash,grouped_cash))
    add("list_payments", "逐笔列流水和合同分摊，amount 为有符号金额，kind 可选收款、退款或未分配。" + explanation,
        params(cash | page | cash_group), obj(dict(**summary, items=array(receipt),**grouped_cash),grouped_cash))
    add("get_payment", "用 payment_id 或流水号 number 二选一查询一笔收退款及分摊合同。" + explanation,
        params(cash, ("payment_id", "number")), receipt)
