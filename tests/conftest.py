"""Tests can only use a temporary SQLite profile. A configured live profile is never opened."""
import os,sys,tempfile
import json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.runtime import apply_local_profile
apply_local_profile()
_tmp=tempfile.TemporaryDirectory(prefix="junru-tests-",ignore_cleanup_errors=True)
os.environ.update(JUNRU_HOME=_tmp.name,JUNRU_PORT='17365',JUNRU_SQLITE="tests",JUNRU_TRIAL='1',JUNRU_VM_ONLY_EXECUTION='0')
import pytest
from fastapi.testclient import TestClient
from backend import db,auth
from backend.app import app,UI_ORIGIN
from backend.models import Base,uid
from backend.config import HOME

assert not db.use_mysql() and HOME==Path(_tmp.name) and db.engine.dialect.name=="sqlite"

class Browser:
    def __init__(self,client):
        self.c=client
    def post(self,url,d,status=200):
        r=self.c.post('/api/'+url,json=d)
        assert r.status_code==status,(url,r.status_code,r.json().get('error',''))
        return r.json()
    def state(self,m='2027-09',suffix=''):
        r=self.c.get('/api/state?month='+m+suffix)
        assert r.status_code==200
        return r.json()
    def totals(self,m='2027-09',suffix=''):
        return self.state(m,suffix)['totals']
    def launch(self):self.post('session/launch',{'ticket':auth.issue_ticket()})
    def cmd(self,action,key=None,expect=200,**data):
        return self.post('command',dict(action=action,key=key or uid(),data=data),expect)
    def parse(self,text,kind='auto',**kwargs):
        return self.post('assistant/parse',dict(dict(month='2027-09',text=text,kind=kind,key=uid()),**kwargs))
    def confirm(self,draft,expect=200,key=None,**extra):
        data=dict(id=draft['id'],version=draft['version'],confirmed=True,records=draft["records"])
        return self.cmd('draft_confirm',key=key,expect=expect,**(data|extra))
    def use(self,user_id):
        from backend.admin import check_password
        from backend.models import User
        pw=uid()
        with db.Session.begin() as s:
            u=s.get(User,user_id)
            u.pw_hash=check_password(pw);name=u.username
        self.post('session/login',dict(username=name,password=pw))

@pytest.fixture
def web(monkeypatch,tmp_path):
    from backend import artifacts,projects
    monkeypatch.setattr(projects,'catalog_root',lambda:tmp_path/'developer-catalog')
    old_home=artifacts.home
    # Each database is dropped between tests. Give its file shelf the same lifetime.
    monkeypatch.setattr(artifacts,"home",lambda user:tmp_path/"files"/old_home(user).name)
    assert not db.use_mysql() and db.engine.dialect.name=='sqlite'
    Base.metadata.drop_all(db.engine)
    with TestClient(app,base_url=UI_ORIGIN,headers={'X-Junru':'workspace'})as client:
        w=Browser(client);w.launch()
        yield w


@pytest.fixture
def scripted_model(web, monkeypatch):
    """Provide explicit model output, without interpreting the input in the test double.

    The app still exercises policy selection, consent, metering, response decoding
    and authorization. A separate loopback server in test_assistant covers HTTP.
    """
    from backend import assistant

    provider = web.cmd(
        'provider', name='测试模型', base_url='https://model.invalid/v1',
        models=['fixture-model'], api_key=uid(),
    )
    web.cmd('rule', scope='global', scope_id='all', mode='remote',
            provider_id=provider['id'], model='fixture-model', version=1)

    class ScriptedModel:
        def __init__(self):
            self.calls = []
            self.reply = None

        def invoke(self, provider_config, model, messages, *args, **kwargs):
            assert provider_config.id == provider['id']
            assert model == 'fixture-model'
            self.calls.append(messages)
            return json.dumps(self.reply, ensure_ascii=False)

        def submit(self, text, reply, *, kind='auto', key=None, expect=200):
            self.reply = reply
            rule = web.state()['model']
            return web.post('assistant/parse', dict(
                month='2027-09', text=text, kind=kind, key=key or uid(),
                consent=True, policy=[rule['id'],rule['version'],rule['provider_version']],
            ), expect)

        def __call__(self, text, result_kind, *records, **options):
            return self.submit(text, dict(kind=result_kind, records=list(records)), **options)

    model = ScriptedModel()
    monkeypatch.setattr(assistant, 'invoke', model.invoke)
    return model
