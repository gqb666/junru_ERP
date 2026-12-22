"""Reconcile individual 1688 advertising solution reports in one authorized shop."""
from collections import defaultdict
from datetime import date,timedelta
import re
import unicodedata

from . import commerce,store_analytics as sa
from .core import need
from .models import now

PLANS="shop_1688_ad_plans"
RECORDS="shop_1688_ad_records"
LOOKUPS={PLANS,RECORDS}
SKA="SKA专属定制方案"
SOURCE="个性模式方案"

def key(value):
    text=unicodedata.normalize("NFKC",str(value)).casefold()
    text=re.sub(r"[\s_—-]","",text).removeprefix("ska")
    return re.sub(r"(?<!\d)0?(\d{1,2})[.月]0?(\d{1,2})(?:日|号)?(?!\d)",r"\1.\2",text)


def bind(name,args,skill,text,previous=()):
    """Use an explicit, grounded solution filter on the authorized store only.

    Free-form skills are interpreted by the model. When it sends a local
    nickname as a plan filter, recover an unambiguous ID printed beside it.
    Never turn a date, budget or an audience tag into an identifier.
    """
    if name not in LOOKUPS:return args
    fields=("plan","solution","category","label")
    store=args.get("store","").removeprefix("1688")
    content=skill["content"] if skill and skill.get("channel")=="agent1688" else ""
    known=set()
    matches=set()
    requested=set()
    user=key(text)
    names={key(args[k]) for k in fields if args.get(k) and args[k] not in (SOURCE,SKA)}
    shops=commerce.alias_names(False) if content else []
    for sentence in re.split(r"[。；;\n]",content):
        stores={s.removeprefix("1688") for s in shops if s.removeprefix("1688") in sentence}
        if stores and stores!={store}:continue
        ids=set(re.findall(r"(?:ID|方案\s*(?:ID|编号|号)?|编号)\s*[：:=为是]?\s*([1-9][0-9]{0,22})(?![\d.]|[-/]\d)",sentence,re.I))
        ids.update(re.findall(r"(?:就是|对应|等于|[=：:])\s*([1-9][0-9]{4,22})(?![\d.]|[-/]\d)",sentence))
        known.update(ids)
        if len(ids)!=1:continue
        quoted={key(v) for v in re.findall(r'[「“"‘]([^」”"’\n]{1,80})[」”"’]',sentence)}
        mentions={k for k in quoted if k and re.search(re.escape(k)+r"(?!\d)",user)}
        if mentions:requested.update(ids)
        short={re.sub(r"\d{1,2}\.\d{1,2}$","",k) for k in mentions}
        if names and (names<=quoted|{k for k in short if len(k)>=2}
                      or not quoted and all(len(k)>=2 and k in key(sentence) for k in names)):
            matches.update(ids)
    sid=args.get("solution_id")
    if len(matches)==1:
        found=next(iter(matches))
        need(sid is None or sid==found,"方案编号与当前技能中的简称不符，请核对后重试。",422,"ALIAS_MISMATCH")
        sid=found
    if len(matches)>1:need(False,"简称对应多个方案，请核对方案编号。",422,"ALIAS_MISMATCH")
    if not sid:return args
    if len(requested)==1 and sid not in requested and sid not in text:
        need(False,"方案编号与用户指定的简称不一致，请使用当前技能中对应的编号。",422,"ALIAS_MISMATCH")
    explicit=re.search(r"(?<!\d)"+re.escape(sid)+r"(?!\d)",text)
    follow=any(n in LOOKUPS and a.get("solution_id")==sid and a.get("store","").removeprefix("1688")==store for n,a in previous)
    need(sid in known or explicit or follow,"请使用本店在问题、技能或已核对记录中明确提供的方案编号。",409,"SHOP_AUTH_REQUIRED")
    if names:need(matches=={sid},"按编号查询时请去掉其他计划和标签筛选。",422,"ALIAS_MISMATCH")
    return {k:v for k,v in args.items() if k not in fields}|dict(solution_id=sid)


def _signature(row, source):
    # TOTAL carries visitor counts, not the requested number of inquiries.
    # Only use it to identify the solution. All six metrics come from the ad report.
    spent = sa.num(row.get("消耗" if source else "消耗金额/元"))
    clicks = sa.num(row.get("点击pv" if source else "点击量"))
    day = sa.iso(row.get("统计时间"))
    if day and spent is not None and clicks is not None:
        return day, spent, clicks
    return None


def reconcile(customers, audience):
    """Accept only unambiguous, day-level matches covering every active SKA row."""
    reports, totals = defaultdict(list), defaultdict(list)
    for row in customers:
        dims = sa.dimensions(row)
        if dims["category"] == SKA and dims["solution"] == SOURCE:
            reports[sa.iso(row["统计时间"])].append(row)
    for row in audience:
        if row.get("ID类型") == "campaign" and row.get("标签类型") == "TOTAL" and str(row.get("解决方案类型")) == "34":
            totals[sa.iso(row["统计时间"])].append(row)
    assigned, missing = {}, {}
    for day, rows in sorted(reports.items()):
        groups, refs, campaigns = defaultdict(list), defaultdict(list), set()
        valid = True
        for row in rows:
            groups[_signature(row, False)].append(row)
        for ref in totals[day]:
            campaign = sa.code(ref.get("计划ID/解决方案ID"))
            solution = sa.code(ref.get("解决方案ID"))
            if not campaign or not solution or campaign in campaigns:
                valid = False
            campaigns.add(campaign)
            refs[_signature(ref, True)].append(solution)
        if not valid or None in groups or groups.keys() != refs.keys() or any(
                len(set(refs[k])) != 1 or len(refs[k]) != len(group) for k,group in groups.items()):
            missing[day] = rows
            continue
        by_id = defaultdict(list)
        for k, group in groups.items():
            by_id[refs[k][0]].extend(group)
        assigned[day] = by_id
    return assigned, missing


def period_text(days):
    if not days:
        return "无"
    days = sorted(map(date.fromisoformat,days))
    spans = []
    start = end = days[0]
    for dt in days[1:]:
        if (dt-end).days != 1:
            spans.append(sa.window(start,end))
            start = dt
        end = dt
    return "、".join([*spans,sa.window(start,end)])


def solution_data(link, start, end):
    customers = sa.ad_read(link,"ad_plans",{"_exclude_joint":True},start,end)
    # A missing attribution day stays unresolved. Never distribute by budget,
    # position, name, or the presence of an audience label.
    audience = sa.ad_read(link,"ad_audience",{"tag":"TOTAL"},start,end)
    return reconcile(customers, audience)


def lookup(name, args):
    store = sa.store_name(args["store"],False)
    link = sa.authorized(store,False)
    start, end = sa.between(args)
    sid = args["solution_id"]
    assigned, missing = solution_data(link,start,end)
    commerce.verify_snapshot(link)
    days = {d:v[sid] for d,v in assigned.items() if sid in v}
    selected = [row for rows in days.values() for row in rows]
    unconfirmed = set(missing)
    for i in range((end-start).days+1):
        day=(start+timedelta(days=i)).isoformat()
        if day not in days:
            unconfirmed.add(day)
    note = (f"{store}「{SOURCE}」，方案 ID {sid}。"
            "按同店同日的消耗和点击逐组核对方案编号，询盘取广告报表条数。已包含在同名 SKA 汇总及全店合计中，不能重复相加。")
    if unconfirmed:
        note += f" 实际可核对日期为 {period_text(days)}。未归属或缺少明细的日期为 {period_text(unconfirmed)}，不能按零或全期计。"
    if not selected:
        note += " 本次未取得可单列的方案明细。"
    if len(note)>620:
        note=(f"{store}「{SOURCE}」，方案 ID {sid}。"
              f"已核对 {len(days)} 天，未归属 {len(unconfirmed)} 天。按实际核对日期统计，不与同名汇总相加。")
    values = [("spend","消耗","¥"),("clicks","点击次数","#"),("cpc","点击成本","¥"),
              ("inquiries","询盘量","#"),("cvr","询盘转化率","%"),("cpl","询盘成本","¥")]
    columns = [("工具","s"),("方案ID","s"),("核对日期","s")]+[(k,f) for _,k,f in values]
    def display(day, rows):
        stats=sa.ad_metrics(rows)
        return [SOURCE,sid,day]+[stats[k] for k,_,_ in values]
    rows = []
    if selected:
        if name==RECORDS:
            rows=[display(d,v) for d,v in sorted(days.items())]
        else:
            rows=[display(period_text(days),selected)]
    totals = sa.ad_summary(sa.ad_metrics(selected)) if selected else []
    data = sa.table(columns,rows,sa.window(start,end),note,totals)
    return sa.slice_result(data|dict(store=store,action="ad_solution_detail",title="SKA 方案核对",at=now()),args)
