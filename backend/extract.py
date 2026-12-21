"""File decoding and typed validation of already extracted model fields.
Only the configured model sees natural language. No input matching or local extraction.
"""
import io,re
from datetime import date,datetime
from decimal import Decimal
from zipfile import ZipFile
from sqlalchemy import select
from .models import Customer,Sale
from .trading import identify
from .core import CHANNELS,ORDER_CHANNELS,PRODUCTS,Rule,need,norm,datestr,cents,normalize_phone

def read_amount(value):
    if not value:return ''
    try:
        cents(value)
        return str(value).replace(',','')
    except Rule:
        raise Rule("模型返回了无效金额，未生成草稿。请核对原文或手工填写",422) from None

def valid_date(value,notes):
    if not value:return ''
    try:return datestr(value)
    except Rule:
        notes.append('模型返回的日期格式有误，请补充')
        return ''

def val(obj,key,n=140):
    x=obj.get(key)
    if not isinstance(x,(str,int,float)) or isinstance(x,bool):return ''
    v=str(x).strip()
    if v in ("null","undefined","未提供","未知","未填写","未提及","无") or len(v)>n:return ''
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','',v)

def to_draft(s,u,raw,kind,month,staff,notes):
    """Only display fields pass through. No model IDs, actions or privilege-bearing fields."""
    need(isinstance(raw,dict),"模型返回了不完整的字段，请重试或手工登记")
    who=val(raw,"owner",60)
    people=[p for p in staff if who in (p.name,p.username)]
    if len(people)==1:person=people[0]
    elif not who and u.role=='sales':person=u
    else:person=None
    if who and not person:notes.append("跟进人未匹配或有重名，请选择")
    owner=person.id if person else ""
    from .store_sources import retired,PRIMARY
    if retired(val(raw,"store",64)) or retired(val(raw,"platform")):
        raw={**raw,"store":PRIMARY}
        if kind=="inquiry":raw["platform"]=PRIMARY
        notes.append("联营已停用，已带出君如店，请核对后再确认。")
    if kind=='slip':
        from .slips import from_model,preview
        row=from_model(raw,month)
        row['owner_id']=owner
        return preview(row,month,notes)
    datekey='signed_on' if kind=='order' else 'date'
    on=valid_date(val(raw,datekey),notes)
    if not on:notes.append('请补签约日' if kind=='order' else '请补询盘日期')
    if on and on[:7]!=month:notes.append("业务日期不在当前所选月")
    if kind=="inquiry":
        from . import shops
        platform=val(raw,"platform")
        store=val(raw,"store",64)
        if store in shops.FAMILY and (not platform or shops.base(platform)==shops.base(store)):platform=store
        if platform not in shops.PLATFORMS:
            if platform=="线下开发":notes.append("线下客户不计询盘，请走客户建档")
            platform=""
        team=val(raw,'team',48) or (person.team if person else "")
        if person and team!=person.team:notes.append('分组和人员不匹配，请核对')
        account=val(raw,"account",128)
        phone=val(raw,"phone",38)
        try:_,tag,_=normalize_phone(phone)
        except Rule:notes.append('请核对电话');tag=''
        hits,phones=identify(s,platform,account,tag)
        if hits:notes.append("平台账号已存在，系统将判重或转待核")
        elif phones:notes.append('有同号档案，将进入待核')
        return dict(date=on,account=account,phone=phone,team=team,owner_id=owner,platform=platform),notes
    name=val(raw,'name') or val(raw,'unit')
    cid=''
    if name and owner:
        matches=list(s.scalars(select(Customer).where(Customer.owner_id==owner,Customer.name==name,Customer.stage!='已关联')))
        if len(matches)==1:
            cid=matches[0].id;notes.append("匹配到同名客户，请核对关联")
        elif len(matches)>1:notes.append("同名客户有多条，请指定档案")
    num=val(raw,'number',100)
    if num and s.scalar(select(Sale.id).where(Sale.number==norm(num).upper())):notes.append('合同号已存在，需核对原单')
    channel=val(raw,"channel")
    from .deals import FIELDS,STORES
    extra={k:val(raw,k,240 if k=='address' else 80) for k in FIELDS if val(raw,k,240 if k=='address' else 80)}
    for key in ('won_on','lead_on'):
        if key in extra:extra[key]=valid_date(extra[key],notes)
    if 'rate' in extra:extra['rate']=extra['rate'].rstrip('%％').strip()
    if channel not in ORDER_CHANNELS:channel="待定"
    category=val(raw,"category")
    if category not in ("首购","复购"):category="待核"
    lines=[]
    arr=raw.get('lines')
    if isinstance(arr,list):
        need(len(arr)<=32,'产品明细超过 32 条，请拆分后再处理')
        for line in arr:
            if not isinstance(line,dict):continue
            product=val(line,"product")
            lines.append(dict(product=product if product in PRODUCTS else "",amount=read_amount(val(line,'amount'))))
    amount=read_amount(val(raw,'amount'));discount=read_amount(val(raw,"discount"))
    if len(lines)==1 and not lines[0]['amount'] and amount and not discount:lines[0]['amount']=amount
    if not amount and lines and all(l["amount"] for l in lines):
        amount=str(sum(Decimal(i['amount']) for i in lines)-Decimal(discount or 0));notes.append("金额按明细计算，请核对")
    if not lines:lines=[dict(product="",amount=amount if not discount else '')]
    return dict(name=name,unit=val(raw,'unit') or name,number=num,signed_on=on,owner_id=owner,customer_id=cid,channel=channel,
        category=category,payment_terms=val(raw,"payment_terms",160),amount=amount,discount=discount,lines=lines,note=val(raw,'note',1000),deal=extra),notes

def from_file(name,blob):
    """Return plain text only. Skip retired tabs and never evaluate formulas."""
    need(0<len(blob)<=5*1024*1024,'文件应小于 5 MB 且不能为空')
    suffix=name.rsplit('.',1)[-1].lower()
    try:
        if suffix=='pdf':
            import pypdf
            pdf=pypdf.PdfReader(io.BytesIO(blob))
            need(not pdf.is_encrypted and len(pdf.pages)<=12,'暂支持未加密且不超过 12 页的 PDF')
            result='\n'.join(p.extract_text() or ""for p in pdf.pages)
        elif suffix=='xlsx':
            from openpyxl import load_workbook
            with ZipFile(io.BytesIO(blob)) as z:
                need(sum(i.file_size for i in z.infolist())<32*1024**2 and len(z.infolist())<500,"表格过大，请只上传要录入的行")
            book=load_workbook(io.BytesIO(blob),read_only=True,data_only=False,keep_links=False)
            sheets=[tab for tab in book if tab.sheet_state=='visible' and not re.search(r'停[)）\]】\s]*$',tab.title)]
            need(len(sheets)==1,'请单独另存一个在用工作表，系统跳过隐藏和带「停」的表')
            sheet=sheets[0]
            need((sheet.max_row or 0)<=100 and (sheet.max_column or 0)<=60,'请仅上传要录入的内容，单批最多 30 行')
            lines=[]
            for rr in sheet.iter_rows(max_row=101,max_col=60):
                values=[]
                for c in rr:
                    v=c.value
                    if v is None or c.data_type=='f':v=''
                    if isinstance(v,(datetime,date)):v=v.strftime("%Y-%m-%d")
                    if isinstance(v,int) and re.fullmatch("0{2,30}",c.number_format or ''):v=str(v).zfill(len(c.number_format))
                    values.append(str(v).replace("\t"," ").replace("\n"," "))
                if any(values):lines.append('\t'.join(values).rstrip('\t'))
            book.close()
            result='\n'.join(lines)
        elif suffix in ['csv','txt','tsv']:
            try:result=blob.decode('utf-8-sig')
            except UnicodeDecodeError:result=blob.decode('gb18030')
            if suffix=='csv':
                import csv
                result='\n'.join('\t'.join(v.replace("\t"," ").replace("\n"," ")for v in r)for r in csv.reader(io.StringIO(result)))
        else:raise Rule('请使用 PDF、XLSX、CSV、TXT 或 TSV')
    except Rule:raise
    except Exception:raise Rule('未能读取该文件，请检查格式或直接粘贴原文')from None
    need(result.strip(),'文件没有可读文字，扫描件请改用支持图片的模型')
    need(len(result)<=18000,'文件内容过长，请只保留本次需要录入的部分')
    return result.strip()