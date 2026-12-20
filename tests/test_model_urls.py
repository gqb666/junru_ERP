"""Transport consent is scoped to the precise service root, including port and path.
All requests to the reserved example IP use a mock transport, never a network connection.
"""
import secrets

import httpx
import pytest

from backend import admin,assistant
from backend.core import Rule


@pytest.mark.parametrize("raw,expected",[
    ('https://gateway.example', 'https://gateway.example/v1'),
    ('https://gateway.example/v1/', 'https://gateway.example/v1'),
    ('https://gateway.example/compatible/v1/models','https://gateway.example/compatible/v1'),
    ('https://gateway.example/other/chat/completions/', 'https://gateway.example/other'),
    ('http://127.0.0.1:10000/v1','http://127.0.0.1:10000/v1'),
])
def test_normalization(raw, expected):
    assert admin.validate_base_url(raw)==expected


def test_confirmed_http_end_to_end(web,monkeypatch):
    host="http://192.0.2.123:3000"
    base=host+"/v1"
    secret=secrets.token_hex(20)
    calls=[]
    def respond(req):
        assert req.headers.get('authorization')=='Bearer '+secret
        calls.append((req.method,str(req.url)))
        if req.url.path=="/v1/models":
            return httpx.Response(200,json={"data":[{"id":"demo-b"},{"id":"demo-a"}]})
        return httpx.Response(200,json={"choices":[{"message":{"content":"OK"}}]})
    real_client=httpx.Client
    def mock_client(**settings):
        assert settings["follow_redirects"] is False
        return real_client(transport=httpx.MockTransport(respond),**settings)
    monkeypatch.setattr(assistant.httpx,'Client',mock_client)
    entry=dict(base_url=host,api_key=secret)
    web.post('admin/models',entry,422)
    web.cmd('provider',name="HTTP 测试",models=['demo-a'],**entry,expect=422)
    for wrong in (True,host+'/other',host.replace('3000','3001')+'/v1'):
        web.post("admin/models",entry|dict(http_approval=wrong),422)
    assert not calls
    allow=entry|dict(http_approval=base)
    assert web.post("admin/models",allow)["models"]==["demo-a","demo-b"]
    pid=web.cmd('provider',name="HTTP 测试",models=['demo-a'],**allow)['id']
    provider=web.state()['providers'][0]
    assert provider['base_url']==base and provider['has_key']
    assert secret not in str(provider)
    web.post("admin/models",dict(base_url=base,id=pid,version=1,http_approval=base))
    web.post("admin/models",dict(base_url=base+'/v2',id=pid,version=1,http_approval=base+'/v2'),422)
    web.post('admin/test',dict(id=pid,version=1,model="demo-a"))
    web.cmd('rule',scope='global',scope_id='all',mode='remote',provider_id=pid,model='demo-a',version=1)
    info=web.state()['model']
    assert info['plaintext'] and info['endpoint']=='192.0.2.123:3000'
    assert calls==[("GET",base+"/models"),("GET",base+"/models"),("POST",base+"/chat/completions")]


def test_redirect_not_followed(monkeypatch):
    visited=[]
    def respond(req):
        visited.append(req.url.path)
        return httpx.Response(302,headers={'Location':'https://example.invalid/elsewhere'})
    real_client=httpx.Client
    monkeypatch.setattr(assistant.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(respond),**kw))
    with pytest.raises(Rule,match='重定向'):
        assistant.list_models('https://example.invalid/v1',secrets.token_hex(22))
    assert visited==['/v1/models']
