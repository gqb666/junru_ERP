"""Single-request chat adapter tests. No configured provider or application server is used."""
import asyncio
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from backend import chat_model, config
from backend.core import Rule
from backend.models import Provider

MESSAGES = [{"role":"user","content":"模拟查询"}]
TOOLS = [{"type":"function","function":{"name":"monthly","parameters":{"type":"object"}}}]


def encode(piece):
    return json.dumps(piece, ensure_ascii=False).encode()


def delta(value, finish=None):
    return b"data: " + encode({"choices":[{"delta":value, "finish_reason":finish}]}) + b"\r\n\r\n"


def fn(name, args, index=0):
    return {"index":index, "function":{"name":name, "arguments":args}}


@pytest.fixture
def service():
    state = SimpleNamespace(requests=[], mime="text/event-stream; charset=utf-8",
                            parts=[], status=200, gate=threading.Event())
    token = secrets.token_hex(16)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append(body)
            if self.path!="/v1/chat/completions" or self.headers.get("Authorization")!="Bearer "+token:
                self.send_response(401)
                self.end_headers()
                return
            self.send_response(state.status)
            self.send_header("Content-Type",state.mime)
            if state.status==307:
                self.send_header("Location","/new-address")
            self.end_headers()
            try:
                for part in state.parts:
                    if part is None:
                        state.gate.wait(4)
                    else:
                        self.wfile.write(part)
                        self.wfile.flush()
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
                pass

    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        state.provider=Provider(base_url=f"http://127.0.0.1:{server.server_port}/v1",
                                key_cipher=config.encrypt(token))
        thread=threading.Thread(target=server.serve_forever,args=(0.01,),daemon=True)
        thread.start()
        try:
            yield state
        finally:
            state.gate.set()
            server.shutdown()
            thread.join(2)


def collect(state, **kwargs):
    async def run():
        return [event async for event in chat_model.stream(state.provider,"fixture",MESSAGES,**kwargs)]
    return asyncio.run(run())


def test_sixty_native_calls_share_one_stream(service):
    service.parts=[delta({"tool_calls":[fn("monthly",json.dumps({"offset":i}),i) for i in range(60)]},"tool_calls")]
    assert collect(service,tools=TOOLS)==[("call",dict(name="monthly",arguments={"offset":i})) for i in range(60)]


def test_text_and_parallel_fragmented_calls(service):
    first=delta({"content":"正在查询"})
    split=first.index("查".encode())+1
    service.parts=[
        b": keepalive\r\n\r\n", first[:split], first[split:-1], first[-1:], None,
        delta({"tool_calls":[fn("mon",'{"month":"20'), fn("monthly",'{"month":"2027-',1)]}),
        delta({"tool_calls":[fn("",'08"}',1),fn("thly",'27-09"}')]}),
        delta({"content":"。"},"tool_calls"),
        b'data: {"choices":[],"usage":{}}\n\ndata: [DONE]\n\n',
    ]

    async def run():
        events=chat_model.stream(service.provider,"fixture",MESSAGES,TOOLS)
        async with asyncio.timeout(3):
            assert await anext(events)==("text","正在查询")
        service.gate.set()
        return [item async for item in events]
    assert asyncio.run(run())==[
        ("text","。"),
        ("call",{"name":"monthly","arguments":{"month":"2027-09"}}),
        ("call",{"name":"monthly","arguments":{"month":"2027-08"}}),
    ]
    assert service.requests==[dict(model="fixture",stream=True,messages=MESSAGES,tools=TOOLS,tool_choice="auto")]


def test_streaming_provider_returns_plain_json_and_nonstream_call(service):
    service.mime="application/json"
    service.parts=[encode({"choices":[{"message":{"content":"模拟完成"}}]})]
    assert collect(service)==[("text","模拟完成")]
    assert set(service.requests[0])=={"model","stream","messages"}
    service.parts=[encode({"choices":[{"message":{"tool_calls":[fn("monthly",'{"month":"2027-09"}')]}}]})]
    assert collect(service,tools=TOOLS,streaming=False)==[("call",{"name":"monthly","arguments":{"month":"2027-09"}})]
    assert service.requests[-1]["stream"] is False


def test_unsupported_is_explicit_never_retries_or_redirects(service):
    for code in (400,404,405,422):
        service.status=code
        for kwargs in ({},{"tools":TOOLS,"streaming":False}):
            with pytest.raises(chat_model.Unsupported) as exc:
                collect(service,**kwargs)
            assert exc.value.status==code
        with pytest.raises(Rule):
            collect(service,streaming=False)
    for code in (307,401,403,429,503):
        service.status=code
        service.parts=[b'{"error":"private upstream text"}']
        with pytest.raises(Rule) as exc:
            collect(service,tools=TOOLS)
        assert exc.value.status==(429 if code==429 else 502)
        assert 'private' not in str(exc.value)
    assert len(service.requests)==17


def test_invalid_incomplete_and_unavailable_calls_never_execute(service):
    for parts in (
        [delta({"tool_calls":[fn("monthly","{}")]})],  # EOF before [DONE] or finish_reason.
        [delta({"tool_calls":[fn("monthly","{}")]}),b'data: null\n\n'],
        [delta({"tool_calls":[fn("monthly","{}")]},"length")],
        [delta({"tool_calls":[fn("monthly","{}"),fn("monthly","[]",1)]},"tool_calls")],
        [delta({"tool_calls":[fn("monthly","{}"),fn("other","{}",1)]},"tool_calls")],
        [delta({"tool_calls":[fn("monthly","{")]},"tool_calls")],
        [b'data: {"error":{"message":"private"}}\n\n'],
        [b'data: invalid\n\n'],
    ):
        service.parts=parts
        seen=[]
        async def run():
            async for event in chat_model.stream(service.provider,"fixture",MESSAGES,TOOLS):
                seen.append(event)
        with pytest.raises(Rule) as exc:
            asyncio.run(run())
        assert exc.value.status==502 and not seen
        assert "private" not in str(exc.value)


def test_limits_include_unterminated_frames(service,monkeypatch):
    monkeypatch.setattr(chat_model,"MAX_BYTES",32)
    service.parts=[b'data: '+b'a'*100]
    with pytest.raises(Rule,match="过长"):
        collect(service)
    monkeypatch.setattr(chat_model,"TOTAL_SECONDS",0.1)
    service.parts=[None]
    with pytest.raises(Rule) as exc:
        collect(service)
    assert exc.value.status==504


def test_task_cancellation_is_not_handled_as_a_model_error(service):
    service.parts=[delta({"content":"第一段"}),None]
    async def run():
        events=chat_model.stream(service.provider,"fixture",MESSAGES)
        assert await anext(events)==("text","第一段")
        pending=asyncio.create_task(anext(events))
        await asyncio.sleep(0)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        service.gate.set()
        await events.aclose()
    asyncio.run(run())



def test_separate_and_split_hidden_blocks_never_enter_chat(service):
    service.parts=[delta({"reasoning_content":"not user-facing"}),
                   delta({"content":"<thi"}),delta({"content":"nk>private"}),
                   delta({"content":" text</thi"}),delta({"content":"nk>已核对"}),
                   delta({"content":"\n<analysis>private</analysis>两笔。"},"stop")]
    assert collect(service)==[("text","已核对"),("text","\n两笔。")]



def test_public_progress_stream_is_independent_of_private_blocks_and_final_text(service):
    service.parts=[
        delta({"reasoning_content":"private", "reasoning":"not for display"}),
        delta({"public_progress":"先核对"}),None,
        delta({"public_progress":"到账记录。"}),
        delta({"content":"<think>internal</think>已经到账。"},"stop")
    ]
    async def receive():
        events=chat_model.stream(service.provider,"fixture",MESSAGES)
        async with asyncio.timeout(3):
            assert await anext(events)==("progress","先核对")
        service.gate.set()
        return [item async for item in events]
    assert asyncio.run(receive())==[("progress","到账记录。"),("text","已经到账。")]


def test_normal_content_progress_marker_handles_token_splits_and_public_answer(service):
    from backend.chat_model import PublicUpdate
    seq="【进度】核对回款。\n已到账。"
    for n in range(len(seq)+1):
        buf=PublicUpdate()
        rows=list(buf.feed(seq[:n]))+list(buf.feed(seq[n:],final=True))
        assert "".join(s for k,s in rows if k=="progress")=="核对回款。"
        assert "".join(s for k,s in rows if k=="text")=="已到账。"
    for line in ("【合同1】已经签约。","正文中的【进度】文字","【进","这是一条答复。"):
        buf=PublicUpdate()
        rows=[item for c in line for item in buf.feed(c)]+list(buf.feed("",final=True))
        assert "".join(s for k,s in rows if k=="text")==line
    service.parts=[delta({"content":"<think>internal</think>【进"}),delta({"content":"度】先查签约。"}),None,
                   delta({"content":"\n","tool_calls":[fn("monthly","{}")]},"tool_calls")]
    async def run():
        events=chat_model.stream(service.provider,"fixture",MESSAGES,TOOLS)
        async with asyncio.timeout(3):
            assert await anext(events)==("progress","先查签约。")
        service.gate.set()
        return [item async for item in events]
    assert asyncio.run(run())==[("call",{"name":"monthly","arguments":{}})]
