from io import BytesIO
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from openpyxl import Workbook
import pytest
from backend import db
from backend.models import Provider,Draft,uid
from backend.core import Rule
from backend import extract
from backend.config import decrypt

EXAMPLE="2027年9月29日 和苏州远山环保有限公司签订合同，合同编号 JR-2709-009，方形6万元，圆形4万元，合同总额10万元，林晓负责，来源1688，首购"
INQUIRY="2027-09-29 线上询盘 用户ID 00127 平台1688 分组一组 跟进人林晓 电话13800000000"

ORDER_FIELDS = dict(
    number='JR-2709-009', signed_on='2027-09-29', name='苏州远山环保有限公司',
    owner='林晓', channel='1688', category='首购', amount='100000',
    lines=[dict(product='方形', amount='60000'), dict(product='圆形', amount='40000')],
)
INQUIRY_FIELDS = dict(
    date='2027-09-29', account='00127', platform='1688', owner='林晓',
    team='一组', phone='13800000000',
)

def test_no_service_no_implicit_recognizer(web):
    before=web.state()
    assert before['model']['mode']=='unconfigured'
    for kind, text in [('auto', EXAMPLE), ('inquiry', INQUIRY), ('order', EXAMPLE)]:
        web.post('assistant/parse', dict(
            month='2027-09', kind=kind, text=text, key=uid(), consent=True,
        ), 422)
    after=web.state()
    assert after['drafts']==before['drafts']==[]
    assert after['totals']==before['totals']

def test_order_parse_tweak_confirm_once(web,scripted_model):
    initial=web.state()
    key=uid()
    p=scripted_model(EXAMPLE,'order',ORDER_FIELDS,key=key)
    row=p['records'][0]
    assert p["kind"]=="order" and p["status"]=="待确认"
    assert p['model_name']=='fixture-model'
    assert (row['amount'],row['number'],row['signed_on'],row['name'],row['owner_id'])==('100000','JR-2709-009','2027-09-29','苏州远山环保有限公司','S01')
    assert row['lines']==[{'product':'方形','amount':'60000'},{'product':'圆形','amount':'40000'}]
    assert len(web.state()['orders'])==len(initial['orders'])
    assert scripted_model(EXAMPLE,'order',ORDER_FIELDS,key=key)['id']==p['id']
    assert len(scripted_model.calls)==1
    assert EXAMPLE in scripted_model.calls[0][-1]['content']
    web.confirm(p,expect=422,confirmed=False)
    row['lines'][1]['amount']='41000'
    web.confirm(p,expect=422)
    row['amount']='101000'
    k=uid()
    reply=web.confirm(p,key=k)
    assert web.confirm(p,key=k)['id']==reply['id']
    web.confirm(p,expect=409)
    now=web.state()
    assert len(now['orders'])==len(initial['orders'])+1
    assert now['totals']['sales']==initial['totals']['sales']
    assert now['totals']['pending_amount']==18900000
    assert now['drafts'][0]['status']=='已确认'

def test_inquiry_visibility_and_repeat(web,scripted_model):
    p=scripted_model(INQUIRY,'inquiry',INQUIRY_FIELDS)
    assert p['records'][0]==dict(date='2027-09-29',account='00127',platform='1688',owner_id='S01',team='一组',phone='13800000000')
    row=web.confirm(p)
    item=next(i for i in web.state()['inquiries']if i['id']==row['id'])
    assert item['phone_mask']=='138****0000'
    assert '13800000000' not in json.dumps(web.state())
    assert web.post('contact',{'kind':'inquiry','id':row['id']})['phone']=='13800000000'
    repeated=web.confirm(scripted_model(INQUIRY,'inquiry',INQUIRY_FIELDS))
    assert '重复' in repeated['message']
    assert web.totals()['effective']==6
    with db.Session() as s:
        draft=s.get(Draft,p['id'])
        assert '13800000000' not in draft.payload_enc and INQUIRY not in decrypt(draft.payload_enc)

def test_inquiry_bulk_paste_atomic(web,scripted_model):
    header='日期\t用户ID\t获取平台\t分组\t跟进人员\t联系电话\n'
    raw=header+'2027-09-29\t00201\t百度\t一组\t林晓\t13800000201\n2027-09-30\t00202\t1688\t二组\t林晓\t'
    p=scripted_model(raw,'inquiry',
        dict(INQUIRY_FIELDS,account='00201',platform='百度',phone='13800000201'),
        dict(INQUIRY_FIELDS,account='00202',date='2027-09-30',team='二组',phone=''))
    assert p['count']==2 and p['records'][0]['account']=='00201'
    web.confirm(p,expect=422)
    assert web.totals()['inquiries']==6
    p['records'][1]['team']='一组'
    assert len(web.confirm(p)['ids'])==2 and web.totals()['inquiries']==8

def test_no_guess_signed_on_and_ambiguous_dates(web,scripted_model):
    missing=dict(number='JR-HZ-20',name='演示客户甲',owner='林晓',amount='5000.50',
                 lines=[dict(product='外购',amount='5000.50')])
    p=scripted_model('合同编号 JR-HZ-20，客户：演示客户甲，林晓，外购5000.50元','order',missing)
    assert not p['records'][0]['signed_on']
    web.confirm(p,expect=422)
    p=scripted_model('合同编号 JR-HZ-20，客户：演示客户甲，林晓，外购5000.50元，2027-01-01签，2027-02-01到账',
                     'order',dict(missing,signed_on=''))
    assert not p['records'][0]['signed_on']
    p=scripted_model('签约日期 2027年9月3日，合同号 HT-20035，客户：演示客户乙，方形 10,000.25 元，林晓，10月1日到账',
                     'order',dict(number='HT-20035',name='演示客户乙',owner='林晓',amount='10000.25',
                                  signed_on='2027-09-03',lines=[dict(product='方形',amount='10000.25')]))
    assert p['records'][0]['signed_on']=='2027-09-03'
    assert p['records'][0]['amount']=='10000.25'
    web.cmd('draft_confirm',id=p["id"],version=1,discard=True)
    web.confirm(p,expect=409)
    assert web.totals()['pending']==2

def test_xlsx_visible_sheet_only_no_formulas(web,scripted_model):
    book=Workbook()
    sheet=book.active;sheet.title='运营询盘'
    sheet.append(['日期','用户ID','获取平台','分组','跟进人员','联系电话'])
    sheet.append(['2027-09-29',123,'1688','一组','林晓','=1+2'])
    sheet['B2'].number_format='000000'
    book.create_sheet('老数据(停)').append(['弃用'])
    hidden=book.create_sheet('历史');hidden.append(['隐藏']);hidden.sheet_state='hidden'
    f=BytesIO();book.save(f)
    r=web.c.post('/api/assistant/read-file',files={'file':('test.xlsx',f.getvalue())})
    assert r.status_code==200
    text=r.json()['text']
    assert '停' not in text and '弃用' not in text and '隐藏' not in text and '=1' not in text
    assert '000123' in text
    p=scripted_model(text,'inquiry',dict(INQUIRY_FIELDS,account='000123',phone=''))
    assert p['records'][0]['account']=='000123'
    assert text in scripted_model.calls[0][-1]['content']
    book.create_sheet("其他")
    f=BytesIO();book.save(f)
    with pytest.raises(Rule):extract.from_file('test.xlsx',f.getvalue())

def test_order_bulk_paste(web,scripted_model):
    sample='合同编号\t签约日期\t客户名称\t销售人员\t方形\t圆形\t合同金额\nX-332\t2027-09-29\t镇江通风机\t林晓\t3000\t5000\t8000'
    fields=dict(ORDER_FIELDS,name='镇江通风机',number='X-332',amount='8000',
                lines=[dict(product='方形',amount='3000'),dict(product='圆形',amount='5000')])
    p=scripted_model(sample,'order',fields)
    assert p['kind']=='order' and len(p['records'][0]['lines'])==2
    web.confirm(p)
    p=scripted_model(sample,'order',fields)
    web.confirm(p,expect=409)
    assert web.totals()['pending_amount']==9600000

def test_edit_later_resume_and_stale_form(web,scripted_model):
    d=scripted_model(EXAMPLE,'order',ORDER_FIELDS)
    records=json.loads(json.dumps(d['records']))
    records[0]['number']='CORRECTED-ONE'
    result=web.cmd('draft_save',id=d['id'],version=1,records=records)
    assert result['version']==2 and web.totals()['pending']==2
    web.confirm(d,expect=409)
    saved=web.c.get('/api/drafts/'+d['id']).json()
    assert saved['records']==records
    web.confirm(saved)
    assert next(o for o in web.state()['orders']if o['number']=='CORRECTED-ONE')['status']=='待审核'
    web.cmd('draft_save',id=d['id'],version=3,records=records,expect=409)

def test_result_kind_and_content_are_selected_by_model(web,scripted_model):
    # The entry point is a hint. The model classifies a message as an inquiry.
    entry=scripted_model('请核一下合同金额，这是我的线上询盘。','inquiry',
        dict(INQUIRY_FIELDS,account='01029'),kind='order')
    assert entry['kind']=='inquiry' and entry['records'][0]['account']=='01029'
    assert len(scripted_model.calls)==1
    web.confirm(entry)
    assert web.totals()['inquiries']==7 and web.totals()['pending']==2

def test_no_classifier_fallback_on_incomplete_output(web,scripted_model):
    for invalid in [
        {'records':[ORDER_FIELDS]}, {'kind':'other','records':[ORDER_FIELDS]},
        {'kind':'order','records':[]}, {'kind':'inquiry','records':['invalid']},
    ]:
        scripted_model.submit(EXAMPLE,invalid,expect=502)
    assert not web.state()['drafts']

def test_missing_model_date_stays_empty_even_when_text_has_dates(web,scripted_model):
    for field in ['到账日','回款日期','审批日期','下单日期','付款日期','登记时间']:
        draft=scripted_model('合同编号 JR-2027-09-12，'+field+' 2027-09-16，圆形2万，林晓',
                             'order',dict(ORDER_FIELDS,signed_on='',number='JR-2027-09-12'))
        assert draft['records'][0]['signed_on']==''
        web.confirm(draft,expect=422)

def test_invalid_amount_cannot_create_order(web,scripted_model):
    scripted_model('退货记录','order',dict(ORDER_FIELDS,amount='-30000',lines=[dict(product='方形',amount='-30000')]),expect=422)
    assert not web.state()['drafts'] and web.totals()['pending']==2

@pytest.fixture
def service():
    # Isolated server enforces exact OpenAI-shaped messages and returns known, synthetic fields.
    seen=[];secret=secrets.token_hex(20)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            if self.path!='/v1/models' or self.headers.get('authorization')!='Bearer '+secret:
                self.send_response(401);self.end_headers();return
            payload=json.dumps({"data":[{"id":"model-a"},{"id":"model-b"},{"id":"model-a"}]}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
        def do_POST(self):
            if self.path!='/v1/chat/completions' or self.headers.get('authorization')!='Bearer '+secret:
                self.send_response(401);self.end_headers();return
            body=json.loads(self.rfile.read(int(self.headers['content-length'])))
            seen.append(body)
            text='OK'
            if len(body['messages'])>1:
                row=dict(date="2027-09-28",platform="1688",account="000134",team="一组",owner="林晓",phone="13800000000",
                         owner_id="U0",status="已审核",action='approve')
                text=json.dumps({"kind":"inquiry","records":[row]},ensure_ascii=False)
            if body["model"]=="empty-model":text="不符合字段要求"
            payload=json.dumps(dict(choices=[dict(message=dict(content=text))])).encode()
            self.send_response(200);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
    fake=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    th=threading.Thread(target=fake.serve_forever,daemon=True);th.start()
    yield f'http://127.0.0.1:{fake.server_port}/v1',secret,seen
    fake.shutdown();fake.server_close();th.join(3)

def test_remote_api_policy_inheritance_and_user_quota(web,service):
    base,secret,seen=service
    pid=web.cmd('provider',name='模拟服务',base_url=base,models=['default','dep','personal','empty-model'],api_key=secret,vision=True)['id']
    d=web.state()
    assert secret not in json.dumps(d) and d['providers'][0]['has_key']
    assert web.post('admin/models',dict(id=pid,version=1,base_url=base))['models']==['model-a','model-b']
    web.post('admin/models',dict(id=pid,version=1,base_url=base+'/other'),422)
    assert '连通' in web.post('admin/test',dict(id=pid,version=1,model='dep'))['message']
    with db.Session()as s:assert secret not in s.get(Provider,pid).key_cipher
    web.cmd("provider",expect=422,id=pid,version=2,name='模拟服务',base_url=base+'/v2',models=['dep'])
    web.cmd('rule',scope='global',scope_id='all',mode='remote',provider_id=pid,model='default',version=1)
    assert web.state()['model']['model']=='default'
    web.cmd('rule',scope='department',scope_id='management',mode='remote',provider_id=pid,model='dep')
    assert web.state()['model']['model']=='dep'
    web.cmd('rule',scope='user',scope_id='U0',mode='remote',provider_id=pid,model='personal',quota=1)
    info=web.state()['model']
    assert info['model']=='personal'
    body=dict(kind='inquiry',month='2027-09',key=uid(),text=INQUIRY,policy=[info['id'],info['version'],info['provider_version']])
    web.post('assistant/parse',body,422)
    assert len(seen)==1
    body.update(consent=True)
    p=web.post('assistant/parse',body)
    assert len(seen)==2 and seen[-1]['model']=='personal'
    assert 'tools' not in seen[-1] and '云川环保' not in json.dumps(seen,ensure_ascii=False)
    row=p['records'][0]
    assert row['owner_id']=='S01' and set(row)=={'date','account','platform','team','owner_id','phone'}
    assert web.post('assistant/parse',body)['id']==p['id']
    assert web.state()['model']['used']==1
    web.post('assistant/parse',body|{'key':uid()},429)
    assert len(seen)==2
    web.cmd('rule',scope='user',scope_id='U0',mode='inherit',version=1)
    assert web.state()['model']['model']=='dep'
    web.post('assistant/parse',body|{'key':uid()},409)
    assert web.state()['model']['used']==0
    web.cmd('rule',scope='department',scope_id='management',mode='off',version=1)
    web.post('assistant/parse',body|{'key':uid()},403)
    assert len(seen)==2

def test_invalid_remote_response_cannot_fall_back_to_local(web,service):
    base,secret,seen=service
    pid=web.cmd('provider',name='模拟服务',base_url=base,models=['empty-model'],api_key=secret)['id']
    web.cmd('rule',scope='user',scope_id='U0',mode='remote',provider_id=pid,model='empty-model')
    a=web.state()['model']
    payload=dict(kind='order',month='2027-09',key=uid(),text=EXAMPLE,consent=True,policy=[a['id'],a['version'],a['provider_version']])
    web.post('assistant/parse',payload,502)
    assert not web.state()['drafts']
    web.post('assistant/parse',payload|dict(key=uid(),local=True),422)
    assert len(seen)==1 and not web.state()['drafts']
