"""Read-only 1688 reconciliation. Only the 1688 assistant and its authorized
store view may request original buyer IDs and transcripts. Default to aliases.
"""
from __future__ import annotations
import ast
from collections import defaultdict
from dataclasses import dataclass,field
from datetime import date,datetime,timedelta
import io
import json
import re
import tokenize
import unicodedata
from . import commerce as c
from . import store_analytics as sa
from .core import datestr,day,need,Rule
from .wangwang import account

BATCH="inquiry_data_batch_query"
DAILY="skill_1688_shop_daily_report_get_trade_data"
MAX_BATCHES=40
MAX_BYTES=8*1024*1024
FAILED={"CONFLICT","CONNECTOR_STALE","CONNECTOR_LOGIN_REQUIRED","FORBIDDEN","SHOP_AUTH_REQUIRED","CONNECTOR_PENDING"}
MESSAGE=re.compile(r"(?m)^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d) ([^\r\n：]{1,100})：")
CARD=re.compile(r'商品[：:]\s*(?=\{)')
REDUCT=re.compile(
    r"(?i)(?:https?://|www\.)\S+|[\w.+-]+@[\w.-]+|(?:\+?[\d〇零一二三四五六七八九幺][\s().-]*){7,}"
    r"|(?:微信号?|手机号?|邮箱|电话|地址|收货人|联系人|旺旺号?|账号|v信|vx|weixin|QQ号?)\s*[：:=]?\s*[^，。；\n]{1,100}"
    r"|(?:bearer|password|token|api[-_ ]?key|cookie|secret)\s*[=:：]?\s*\S+|[A-Za-z0-9_+=/-]{20,}")

def valid(ok):
    if not ok:raise Rule("平台询盘数据格式不完整。",409,"INQUIRY_DATA")

def count(value):
    valid(type(value) is int and 0<=value<=10**7)
    return value

def decode(text):
    """Some responses contain a repr of a flat map. Only decode scalar tokens,
    never parse arbitrary Python expressions or run content from the shop."""
    valid(isinstance(text,str) and 0<len(text)<=512*1024)
    def unique(pairs):
        out=dict(pairs)
        valid(len(out)==len(pairs))
        return out
    try:
        if text.lstrip().startswith('{"'):
            row=json.loads(text,object_pairs_hook=unique)
            valid(type(row) is dict)
            return row
        tokens=tokenize.generate_tokens(io.StringIO(text.strip()).readline)
        def scalar(token):
            if token.type==tokenize.STRING and token.string[:1] in ("'",'"'):
                return ast.literal_eval(token.string)
            if token.type==tokenize.NUMBER and re.fullmatch(r"\d{1,12}",token.string):return int(token.string)
            if token.string in ("None","null"):return None
            valid(False)
        valid(next(tokens).string=="{")
        row={}
        for _ in range(32):
            k=scalar(next(tokens))
            valid(type(k) is str and k not in row and next(tokens).string==":")
            row[k]=scalar(next(tokens))
            sep=next(tokens).string
            if sep=="}":
                valid(next(tokens).type in (tokenize.NEWLINE,tokenize.ENDMARKER))
                return row
            valid(sep==",")
    except (SyntaxError,ValueError,StopIteration,tokenize.TokenError,RecursionError):pass
    valid(False)

def batch_data(link,args):
    raw=sa.request(link,BATCH,args)
    valid(isinstance(raw,dict))
    if "response" in raw:
        raw=raw["response"]
        valid(type(raw) is dict and raw.get("success") is True)
        raw=raw.get("data")
    if isinstance(raw,dict) and "success" in raw:
        valid(raw.get("success") is True)
        raw=raw.get("data")
    valid(isinstance(raw,dict) and raw.get("ds")==args["ds"] and isinstance(raw.get("inquiries"),list))
    return raw

class ConversationRows(list):
    """Only complete transcripts can be displayed. An inquiry header can still identify a buyer."""
    def __init__(self):
        super().__init__()
        self.accounts=set()


def observed(chats):
    return {buyer for buyer,_ in chats} | getattr(chats,"accounts",set())


def conversations(link,stamp):
    ds=stamp.replace("-","")
    received=0;expected=None;seen=set();parts=defaultdict(list)
    headers=defaultdict(set)
    out=ConversationRows()
    args=dict(ds=ds,pageSize="20")
    complete=True
    for _ in range(MAX_BATCHES):
        try:page=batch_data(link,args)
        except Rule as e:
            if e.code in FAILED or expected is None:raise
            complete=False;break
        if expected is None:expected=count(page.get("total"))
        valid(count(page.get("total"))==expected and type(page.get("hasMore")) is bool)
        if page.get("failedIdxs") or count(page.get("returnedCount"))!=len(page["inquiries"]):complete=False
        for item in page["inquiries"]:
            try:
                valid(type(item) is dict and type(item.get("dialogueComplete")) is bool)
                idx=sa.code(item.get("idx"))
                valid(idx and idx!="0")
                offset=count(item.get("dialogueOffset"))
                raw=item.get("inquiry_data")
                valid(isinstance(raw,str))
                received+=len(raw.encode("utf8"))
                if received>MAX_BYTES:
                    complete=False
                    break
                row=decode(raw)
                buyer=account(row.get("买家名"))
                valid(buyer and sa.iso(row.get("日期"))==stamp)
                headers[idx].add(buyer)
                valid(type(row.get("对话")) is str)
                parts[idx].append((offset,item["dialogueComplete"],buyer,row["对话"]))
            except (Rule,TypeError,UnicodeError):complete=False
        if received>MAX_BYTES or not page["hasMore"]:break
        cursor=page.get("nextCursor")
        if not isinstance(cursor,str) or not 0<len(cursor)<=4096 or cursor in seen:
            complete=False;break
        seen.add(cursor)
        args=dict(ds=ds,cursor=cursor)
    else:complete=False
    for idx,accounts in headers.items():
        if len(accounts)!=1:
            complete=False
            continue
        out.accounts.update(accounts)
        items=parts[idx]
        if not items:
            complete=False
            continue
        items.sort(key=lambda x:x[0])
        pos=0;utf16=0;prior=False;buyer=items[0][2]
        for offset,done,who,value in items:
            if prior or who!=buyer or offset not in (pos,utf16) or not value:break
            prior=done;pos+=len(value);utf16+=len(value.encode("utf-16-le","surrogatepass"))//2
        else:
            if prior:
                body="".join(x[3] for x in items)
                if any(t[1]==stamp and date_time(stamp+" "+t[2]) for t in MESSAGE.finditer(body)):
                    out.append((buyer,body))
                    continue
        complete=False
    return out,complete and len(out)==expected

def date_time(text):
    if not isinstance(text,str) or len(text)!=19:return None
    try:return datetime.strptime(text,"%Y-%m-%d %H:%M:%S")
    except ValueError:return None

class CustomerRows(dict):
    """Keep merchant identity separate from customer keys and public reports."""
    def __init__(self):
        super().__init__()
        self.sellers=set()


def customers(link,stamp):
    # Last inquiry is a changing CRM field, not a historical event ledger.
    end=(date.fromisoformat(stamp)+timedelta(days=1)).isoformat()
    filters=[dict(field="last_inquiry_time",op=op,value=dt+" 00:00:00") for op,dt in ((">=",stamp),("<",end))]
    out=CustomerRows();total=None;complete=True
    for n in range(1,MAX_BATCHES+1):
        page=c.rpc("call",generation=link["generation"],shop=link["key"],name="customer_list",
                   args=dict(filters=filters,pageNum=n,pageSize=50))
        valid(type(page) is dict and page.get("success") is True and isinstance(page.get("data"),list))
        if total is None:total=count(page.get("total"))
        valid(count(page.get("total"))==total and page.get("pageNo")==n and len(page["data"])<=50)
        for row in page["data"]:
            if not isinstance(row,dict):complete=False;continue
            seller=sa.code(row.get("sellerId"))
            if seller and seller!="0":out.sellers.add(seller)
            t=date_time(row.get("lastInquiryTime"))
            buyer=account(row.get("buyerNick"))
            if not buyer or buyer in out or not t or t.date().isoformat()!=stamp:
                complete=False;continue
            first=date_time(row.get("first_chat_time"))
            out[buyer]=(t.strftime("%H:%M:%S"),first.date().isoformat() if first and first<=t else None)
        if len(out)>=total or not page["data"] or n>=count(page.get("totalPage",0)):break
    else:complete=False
    return out,complete and len(out)==total

def trade_count(link,stamp):
    rows=sa.get_list(sa.request(link,DAILY,{"query_date":stamp}))
    match=[r for r in rows if sa.iso(r.get("日期"))==stamp]
    valid(len(match)==1)
    return count(match[0].get("当日询盘数"))


@dataclass
class Buyer:
    buyer_times:list=field(default_factory=list)
    replies:list=field(default_factory=list)
    cards:dict=field(default_factory=dict)
    messages:list=field(default_factory=list)
    crm:tuple|None=None
    chat:bool=False
    bytes_left:int=18000
    cut:bool=False

    def add(self,body,stamp,preview,original=False):
        self.chat=True
        entries=list(MESSAGE.finditer(body))
        for i,entry in enumerate(entries):
            if entry[1]!=stamp or not date_time(stamp+" "+entry[2]):continue
            at=entry[2]
            user=entry[3].strip()=="买家"
            (self.buyer_times if user else self.replies).append(at)
            line=body[entry.end():entries[i+1].start() if i+1<len(entries) else None].rstrip("\r\n")
            if preview and original:
                self.messages.append(dict(time=at,actor="买家" if user else "店铺",speaker=entry[3],
                                          text=line or "[非文字消息]"))
            if user and (card:=CARD.search(line)):
                try:
                    item,_=json.JSONDecoder().raw_decode(line[card.end():])
                    if (type(item) is dict and (k:=sa.code(item.get("商品id") or item.get("商品ID")))
                            and not re.fullmatch(r"1[3-9]\d{9}",k)):
                        self.cards[k]=True
                        if preview and not original:line="商品卡片 · "+(sa.label(item.get("商品标题"),95) or "未提供标题")
                except (ValueError,RecursionError):pass
            if not preview or original:continue
            if len(self.messages)>=100 or self.bytes_left<=0:self.cut=True;continue
            text=unicodedata.normalize("NFKC",line.encode("utf8","replace").decode("utf8"))
            text=REDUCT.sub("[已隐藏]",text)
            text=" ".join(text.split())
            if len(text)>500:text=text[:500]+"…";self.cut=True
            self.bytes_left-=len(text.encode("utf8"))
            self.messages.append(dict(time=at,actor="买家" if user else "店铺",text=text or "[非文字消息]"))

    def row(self,number):
        source="对话和 CRM" if self.chat and self.crm else "仅对话" if self.chat else "仅 CRM"
        return [number,min(self.buyer_times,default=None),max(self.buyer_times,default=None),
                len(self.buyer_times) if self.chat and self.buyer_times else None,
                len(self.replies) if self.chat and (self.replies or self.buyer_times) else None,
                "、".join(self.cards)[:180] or None,self.crm[1] if self.crm else None,source,
                self.crm[0] if self.crm else None]

def safe_call(function,link,stamp,missing):
    try:return function(link,stamp)
    except Rule as e:
        if e.code in FAILED:raise
        return missing

@dataclass
class Report:
    store:str
    trade:int|None
    buyers:dict
    chat_ok:bool
    crm_ok:bool

    @property
    def ready(self):return self.chat_ok and self.crm_ok

    @property
    def known(self):return len(self.buyers) if self.ready or self.buyers else None

    @property
    def status(self):
        flags=[]
        if not self.chat_ok:flags.append("对话不全")
        if not self.crm_ok:flags.append("CRM 不全")
        if self.trade is None:flags.append("平台汇总缺失")
        return "、".join(flags) if flags else "已核对"

    def row(self):
        chats=sum(b.chat for b in self.buyers.values())
        crm=sum(b.crm is not None for b in self.buyers.values())
        both=sum(b.chat and b.crm is not None for b in self.buyers.values())
        return [self.store,self.known,self.trade,chats if self.chat_ok or chats else None,
                crm if self.crm_ok or crm else None,both if self.ready else None,
                chats-both if self.ready else None,crm-both if self.ready else None,self.status]

def collect(link,store,stamp,preview=False,*,original=False):
    trade=safe_call(trade_count,link,stamp,None)
    chats,chat_ok=safe_call(conversations,link,stamp,([],False))
    crm,crm_ok=safe_call(customers,link,stamp,({},False))
    buyers=defaultdict(Buyer)
    for key in observed(chats):buyers[key].chat=True
    for key,message in chats:buyers[key].add(message,stamp,preview,original)
    for key,record in crm.items():buyers[key].crm=record
    c.verify_snapshot(link)
    return Report(store,trade,dict(buyers),chat_ok,crm_ok)

def scope_date(value):
    stamp=datestr(value)
    need(stamp<=day(),"询盘统计日不能晚于今天。")
    return stamp

BASE_NOTE=("按店铺和日期，把询盘记录和 CRM 当天最后询盘客户按账号合并去重。仅在一方出现也计入，文本不全时保留已核实的账号。"
           "平台询盘数单独列示，不等于去重人数或内部有效首询。CRM 最后询盘日可能随复询变化。")

def compare(args,private):
    stamp=scope_date(args["date"])
    shops=sa.compare_shops(args,private)
    cols=[("店铺","s"),("已核买家","#"),("平台询盘数","#"),("对话买家","#"),("CRM 买家","#"),
          ("两边均有","#"),("仅对话","#"),("仅 CRM","#"),("取数状态","s")]
    def read_shop(name):
        link=sa.authorized(name,private)
        return collect(link,name,stamp),link
    records=[]
    for record,link in sa.by_store(shops,read_shop):
        c.verify_snapshot(link)
        records.append(record)
    complete=all(i.ready for i in records)
    note=BASE_NOTE
    if len(shops)>1:note+=" 各店分别去重后相加，未跨店去重。"
    if not complete:note+=" 缺失或不全的结果不按零计，不给出完整人数。"
    totals=[]
    if complete:totals.append(sa.metric("店内去重合计" if len(shops)>1 else "已核买家",sum(x.known for x in records)))
    if all(x.trade is not None for x in records):totals.append(sa.metric("平台询盘数",sum(x.trade for x in records)))
    return sa.table(cols,[i.row() for i in records],stamp,note,totals)

ID_NOTE="旺旺账号可复制到旺旺搜索。首末时间按买家发言统计。"

def details(link,name,args,previews=None,*,original=False):
    stamp=scope_date(args["date"])
    result=collect(link,name,stamp,previews is not None,original=original)
    cols=[("旺旺账号" if original else "买家","s"),("首条消息","s"),("末条消息","s"),("买家消息","#"),("店铺回复","#"),
          ("商品卡片ID","s"),("CRM 首次沟通日","s"),("来源","s"),("CRM 最后询盘","s")]
    rows=[]
    def first(k):
        buyer=result.buyers[k]
        return (min(buyer.buyer_times,default=buyer.crm[0] if buyer.crm else "99:99:99"),k)
    for n,k in enumerate(sorted(result.buyers,key=first),1):
        buyer=result.buyers[k]
        label=k if original else f"买家 {n:02}"
        rows.append(buyer.row(label))
        if previews is not None and buyer.messages:
            previews[label]=dict(messages=sorted(buyer.messages,key=lambda r:r["time"]),truncated=buyer.cut,
                                 original=original,complete=result.chat_ok)
    summary=[sa.metric("已核买家",result.known),sa.metric("平台询盘数",result.trade),
             sa.metric("有商品卡片",sum(bool(b.cards) for b in result.buyers.values()) if result.chat_ok else None)]
    note=(result.status+"。"+BASE_NOTE+" 商品仅取明确发送的卡片。"+
          (ID_NOTE if original else "首末时间按买家发言。编号仅在本店当日结果内有效。对话内容仅在站内授权查看。"))
    if not result.ready:note+=" 本次取数不完整，已核买家仅为已确认范围。"
    if result.known is None:
        raise Rule("买家对话和 CRM 未返回完整明细，不能判定为零。请稍后重试。",409,"SHOP_FAILED")
    return sa.table(cols,rows,stamp,note,summary)


def message_report(link,name,args):
    """One authorized shop/day. Never broaden a buyer filter on a miss.

    Use the same cursor-validated history as the store dialog. The upstream
    single-buyer shortcut does not carry segment/completeness metadata.
    """
    stamp=scope_date(args["date"])
    target=args.get("buyer_id")
    if target is not None:
        target=account(target)
        need(target,"请使用完整的旺旺账号。")
    chats,complete=conversations(link,stamp)
    c.verify_snapshot(link)
    messages=[]
    for buyer,body in chats:
        if target is not None and target!=buyer:continue
        record=Buyer()
        record.add(body,stamp,True,original=True)
        messages.extend((m["time"],buyer,m) for m in record.messages)
    messages.sort(key=lambda x:(x[0],x[1]))
    if not complete and not messages:
        raise Rule("该日对话未能完整读取，请稍后重试。",409,"SHOP_FAILED")
    # The normal analytics text formatter clips cells at 220 characters.
    # Page long messages by segment instead, preserving every character.
    cols=[("旺旺账号","s"),("时间","s"),("发言方","s"),("发言人","s"),("消息序号","#"),("分段","s"),("原文","s")]
    rows=[]
    for n,(at,buyer,msg) in enumerate(messages,1):
        line=msg["text"]
        size=2400
        count=(len(line)+size-1)//size
        for part in range(count):
            rows.append([buyer,at,msg["actor"],msg["speaker"],n,f"{part+1}/{count}",line[part*size:(part+1)*size]])
    note="按时间排列，连续分段按消息序号拼接。"+ID_NOTE
    if not messages:note="该店当日未返回匹配的对话，请核对旺旺账号和日期。仅有 CRM 的客户不一定有对话。"
    if not complete:note="对话未取全，仅显示已核实部分。"+note
    data=sa.table(cols,[],stamp,note,[sa.metric("消息数",len(messages))])
    data.update(rows=rows,total=len(rows),action="inquiry_messages",title="询盘聊天记录",store=name,at=sa.now())
    return sa.slice_result(data,args)
