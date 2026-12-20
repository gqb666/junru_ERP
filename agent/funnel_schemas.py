"""Read-only customer, inquiry, and deal contracts shared by the MCP transports."""


def register(add, obj, text, nullable, array, ident, day, month, money, num, limit, order, product, common):
    def enum(*values):
        return {"type": "string", "enum": list(values)}

    def inputs(fields, dated=True):
        result = obj(fields, fields)
        if dated:
            result["anyOf"] = [{"required": ["month"]}, {"required": ["start", "end"]}]
        result["dependentRequired"] = {"start": ["end"], "end": ["start"]}
        return result

    def subset(*keys):
        return {key: common[key] for key in keys}

    paging = dict(limit=limit, offset={**num, "maximum": 1000000, "default": 0})
    dates = dict(month=month, start=day, end=day)
    who = subset("seller", "seller_id", "team", "channel", "customer", "customer_id")
    by = enum("seller", "team", "channel", "store", "day")
    boolean = {"type": "boolean"}
    group_meta = dict(group_by=by, group_total=num)
    seller = dict(seller=text(128), team=text(48))
    inquiry_status = enum("有效", "重复", "待核", "无效")
    assignment = enum("待接收", "已接收")
    inquiry_filters = dict(**dates, **who, store=text(80), account=text(128), assigned=assignment,
                           status=inquiry_status, converted=boolean, group_by=by, **paging)
    inquiry_totals = dict(inquiries=num, effective=num, duplicates=num, pending=num, invalid=num,
                          converted=nullable(num))
    inquiry_item = obj(dict(inquiry_id=ident, date=day, account=nullable(text(128)), **seller,
                            channel=text(48), store=nullable(text(80)), status=inquiry_status,
                            assigned=assignment, converted=nullable(boolean)))
    inquiry_groups = array(obj(dict(label=text(192), **inquiry_totals)))
    aggregates = dict(**dates, **inquiry_totals, **group_meta, groups=inquiry_groups)
    add("inquiry_summary", "按询盘获取日期统计总量、有效、重复、待核、无效及截至期末转化。"
        "可按人员、组、平台、店铺或日分组。重复记录不计有效，转化仅计有效首询。",
        inputs(inquiry_filters), obj(aggregates, ("groups", "group_by", "group_total")))
    add("list_inquiries", "列出授权范围内的询盘明细。可按平台账号、客户、店铺、状态、分配与转化筛选。"
        "converted 只筛选有效首询。返回明细 ID，不返回电话。",
        inputs(dict(inquiry_id=ident, **inquiry_filters)),
        obj(dict(**aggregates, total=num, items=array(inquiry_item)), ("groups", "group_by", "group_total")))

    deal_status = enum("待核对", "待选择询盘", "已核对")
    review = enum("待核", "一致", "有差异")
    deal_filters = dict(**common, status=deal_status, review=review, store=text(80), group_by=by, **paging)
    deal_totals = dict(total=num, pending=num, verified=num, choices=num, amount=money, first=num, repeat=num)
    deal_group = obj(dict(label=text(192), **deal_totals))
    deal_item = obj(dict(order_id=ident, external_no=text(100), customer_name=text(140), signed_on=day,
                         **seller, category=text(8), channel=text(48), store=nullable(text(80)),
                         lead_on=nullable(day), won_on=nullable(day), products=array(product, 4),
                         status=deal_status, review=review, amount=money, needs_choice=boolean))
    deal_output = obj(dict(**dates, **deal_totals, **group_meta, groups=array(deal_group),
                           items=array(deal_item), matched=num), ("groups", "group_by", "group_total"))
    add("deal_queue", "按签约日查已审核合同的运营核对进度。未指定状态时，统计全部，明细只列待办。"
        "待选择询盘包含在待核对中。按产品筛选时，金额只算命中产品的净额。",
        inputs(deal_filters), deal_output)
    add("list_deals", "按签约日列已审成交，可筛选合同号、客户、销售、产品、首复购、店铺、核对进度和凭证结果。"
        "按产品筛选时，金额只算命中产品的净额。可分组汇总。",
        inputs(deal_filters), deal_output)

    stages = ("待接收", "待跟进", "已联系", "已报价", "持续跟进", "已签约", "暂停跟进")
    customer_stage = enum(*stages)
    follow_stage = enum(*stages, "转派")
    bucket = enum("预算客户", "非预算客户", "待评估")
    customer_filters = dict(**who, query=text(140), bucket=bucket, **dates, **paging)
    customer_item = obj(dict(customer_id=ident, display_name=text(140), **seller, channel=text(80),
                             stage=customer_stage, bucket=bucket, acquired_on=day,
                             last_follow_on=nullable(day), next_on=nullable(day)))
    add("search_customers", "按名称或联系人关键词 query 查客户档案，不返回电话或联系人。"
        "可按当前跟进人、组、渠道、预算分类、阶段或建档日期筛选。未给日期时跨期查找。同名需用户选定。",
        inputs(dict(**customer_filters, stage=customer_stage), dated=False),
        obj(dict(total=num, items=array(customer_item))))
    follow_item = obj(dict(customer_id=ident, display_name=text(140), **seller,
                           date=day, stage=follow_stage, next_on=nullable(day)))
    add("customer_followups", "按跟进发生日查客户跟进时间线，可按客户、当前负责人、来源、预算类别和跟进时阶段筛选。"
        "仅展示日期、阶段和当前下次跟进日，不返回跟进原文、联系方式。",
        inputs(dict(**customer_filters, stage=follow_stage)),
        obj(dict(**dates, total=num, customers=num, items=array(follow_item))))
