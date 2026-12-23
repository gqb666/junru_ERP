"""Business-chat intake reuses the normal unposted draft and confirmation flow."""
import re
from . import ai_access,assistant,config,db
from .core import need,rights

NAME="prepare_business_draft"
LABEL="起草业务单据"


def kinds(u):
    if "entry" not in ai_access.flags(u) or "draft" not in rights(u):return []
    return [k for k in ("order","slip","inquiry") if k in rights(u)]


def configure(u,turn):
    if turn.shop or turn.skill or not turn.allowed:return
    text=turn.text
    if not re.search("草稿|帮我录入|帮我登记|生成报单|起草|prepare a draft",text,re.I):return
    if re.search("不要|不用|暂不|别录|无需|如何|能否|可以吗|怎么|删除|撤销",text):return
    available=kinds(u)
    if not available:return
    from .agent_runtime import tool
    fields="owner account date platform team phone placed_on lead_on channel store category product address amount rate client_type name number note lead_account signed_on unit discount payment_terms"
    props={key:dict(type="string",maxLength=500) for key in fields.split()}
    props["lines"]=dict(type="array",maxItems=32,items=dict(type="object",properties={
        "product":{"type":"string"},"amount":{"type":"string"}},additionalProperties=False))
    turn.task.capabilities[NAME]=tool(NAME,
        "按本次明确要求创建待本人核对的草稿，不能入账。合同 order、历史群报单 slip、线上询盘 inquiry。"
        "只填用户提供的原始事实。每条的 owner 是明确给出的销售姓名。不要猜测。日期按 YYYY-MM-DD 填写，金额用元。",dict(
        kind=dict(type="string",enum=available),
        records=dict(type="array",minItems=1,maxItems=30,items=dict(type="object",properties=props,additionalProperties=False))
    ),["kind","records"])
    turn.allowed.add(NAME)
    if re.search(r"(?:生成|建立|创建|新建|存为|保存为|起草|写入|做).{0,10}草稿",text):
        turn.task.expect("tool/"+NAME,"起草待核对单据")


def prepare(turn,args):
    from .entry_graph import normalize_records
    kind=args["kind"]
    raw=args["records"]
    fp=config.hash_body([kind,raw])
    key="chat-draft:"+config.sign("agent-draft",turn.key+fp)
    with db.write() as (s,_):
        u=turn.verify(s)
        need(not turn.shop and NAME in turn.allowed and kind in kinds(u),"无权起草此单据。",403,"FORBIDDEN")
        draft=assistant.draft_exists(s,u,key,fp)
        if not draft:
            parsed=[]
            for item in raw:
                row=item.copy()
                if row.get("owner") and (row["owner"] not in turn.text or "@"+row["owner"] in turn.text):
                    row.pop("owner")
                parsed.append((row,[]))
            records,alerts=normalize_records(s,u,kind,turn.month,parsed)
            body=dict(records=records,warnings=alerts)
            need(len(config.serialize(body).encode())<44000,"请拆分较长的草稿明细。")
            draft=assistant.put_draft(s,u,kind,"assistant",turn.model,body,key,fp)
    turn.evidence.sources.append(dict(title="查看录入草稿",route="drafts",draft_id=draft.id,tool=NAME,month=turn.month))
    return dict(summary=f"{len(raw)} 条 · {draft.status}",kind=kind,status=draft.status,count=len(raw))
