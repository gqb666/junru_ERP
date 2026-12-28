"""Single-attempt OpenAI-compatible chat transport. No database or tool execution."""
from __future__ import annotations

import asyncio
import json
import re
from contextlib import AsyncExitStack

import httpx

from . import admin, config
from .agent_core.usage import parse_usage
from .core import Rule, need
from .chat_protocol import MAX_PACKET_CHARS

MAX_BYTES = 8 * 1024 * 1024
MAX_ARGUMENTS = MAX_PACKET_CHARS
TOTAL_SECONDS = 300
READ_SECONDS = 120
_END = object()


class Unsupported(Exception):
    """The caller decides whether another explicitly metered request is appropriate."""

    def __init__(self, status):
        self.status = status
        self.option = None
        super().__init__(f"模型服务未接受当前请求格式（HTTP {status}）")


def _status(code, optional):
    if code == 200:
        return
    if code in (408, 504, 524):
        raise model_timeout()
    if code == 413:
        raise context_limit()
    if optional and code in (400, 404, 405, 422):
        raise Unsupported(code)
    if code in (401, 403):
        raise Rule("模型服务拒绝访问，请管理员核对密钥和模型权限", 502)
    if code == 429:
        raise Rule("模型服务限流或额度不足，请稍后重试", 429)
    if 300 <= code < 400:
        raise Rule("模型服务要求跳转，请管理员填写最终服务地址", 502)
    raise Rule(f"模型服务返回 HTTP {code}，请核对地址和模型 ID", 502)


def context_limit():
    return Rule("本轮资料超出了当前模型的上下文容量。",502,"CONTEXT_LIMIT")


def model_timeout():
    return Rule("模型服务超时，请稍后重试",504,"MODEL_TIMEOUT")


def _timeout_frame(error):
    # OpenAI-compatible proxies can report their timeout in an HTTP 200 stream.
    # Match dedicated error identifiers only, never text echoed from the prompt.
    codes=("408","504","524","timeout","timeout_error","request_timeout","upstream_timeout",
           "gateway_timeout","model_timeout","read_timeout","deadline_exceeded")
    if not isinstance(error,dict):
        return str(error).casefold() in codes
    return any(str(error.get(key,"")).casefold() in codes for key in ("code","type","status","status_code"))


def over_context(message):
    value=message.casefold()
    return any(part in value for part in ("context_length_exceeded","maximum context length","context window exceeded",
               "context window limit","input is too long","prompt is too long","prompt too long","message too long",
               "input token limit","request too large","上下文长度超过","超出上下文","消息过长","输入过长"))


async def _frames(response, deadline):
    """Bound decoded bytes even when a peer never terminates a line.

    Some providers return one JSON response to a streaming request. Sniff the
    first non-whitespace byte rather than relying on the requested format.
    """
    source = response.aiter_bytes()
    # Limit a single unfinished event. Complete frames are consumed immediately.
    # Counting repeated model names, timestamps and SSE headers as answer text
    # used to reject short replies split into many small pieces.
    size = 0
    pending = bytearray()
    data = []
    is_json = None
    previous_cr = False
    while True:
        # Never hold a cancellation scope across a yield into the caller.
        async with asyncio.timeout_at(deadline):
            chunk = await anext(source, None)
        eof = chunk is None
        if not eof:
            if previous_cr and chunk.startswith(b"\n"):
                chunk = chunk[1:]
            previous_cr = chunk.endswith(b"\r")
            pending.extend(chunk.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
        if is_json is None:
            if pending.startswith(b"\xef") and len(pending) < 3 and not eof:
                continue
            if pending.startswith(b"\xef\xbb\xbf"):
                del pending[:3]
            if not pending.strip() and not eof:
                pending.clear()
                continue
            is_json = pending.lstrip().startswith(b"{")
        if is_json:
            need(len(pending)<=MAX_BYTES,"模型返回的单个数据包过长。",502,"MODEL_PACKET_LIMIT")
            if eof:
                yield json.loads(pending)
                yield _END
                return
            continue
        if not eof and b"\r" not in chunk and b"\n" not in chunk:
            need(size+len(pending)<=MAX_BYTES,"模型返回的单个数据包过长。",502,"MODEL_PACKET_LIMIT")
            continue
        if eof:
            pending.extend(b"\n\n")
        lines = pending.split(b"\n")
        pending = lines.pop()
        for line in lines:
            need(size+len(line)<=MAX_BYTES,"模型返回的单个数据包过长。",502,"MODEL_PACKET_LIMIT")
            if line.startswith(b"data:"):
                size+=len(line)+1
                data.append(line[5:].removeprefix(b" "))
            elif not line and data:
                value = b"\n".join(data).strip()
                data.clear()
                size=0
                if value == b"[DONE]":
                    yield _END
                    return
                if value:
                    yield json.loads(value)
        need(size+len(pending)<=MAX_BYTES,"模型返回的单个数据包过长。",502,"MODEL_PACKET_LIMIT")
        if eof:
            return


def _append_calls(acc, fragments):
    need(isinstance(fragments, list), "模型返回的工具调用格式有误", 502)
    for position, fragment in enumerate(fragments):
        index = fragment.get("index", position)
        # The provider's index joins fragments. Count actual executions only
        # after the complete batch has been validated and deduplicated.
        need(type(index) is int and index>=0, "模型返回的工具序号有误", 502)
        need(fragment.get("type", "function") == "function", "模型请求了不支持的工具类型", 502)
        fn = fragment.get("function") or {}
        part = acc.setdefault(index, {"name": "", "args": []})
        name, args = fn.get("name") or "", fn.get("arguments") or ""
        need(isinstance(name, str) and isinstance(args, str), "模型返回的工具参数格式有误", 502)
        part["name"] += name
        need(len(part["name"]) <= 128, "模型返回的工具名称过长", 502)
        if args:part["args"].append(args)


def _complete_calls(acc, allowed):
    calls = []
    for index in sorted(acc):
        name = acc[index]["name"]
        if not allowed:
            raise UnexpectedCalls({value["name"] for value in acc.values()})
        need(name in allowed, "模型请求了未开放的查询工具", 502,"MODEL_UNKNOWN_TOOL")
        raw = "".join(acc[index]["args"])
        need(len(raw) <= MAX_ARGUMENTS, "本次工具参数没有完整接收，尚未执行。", 502,"MODEL_PACKET_LIMIT")
        try:
            args = json.loads(raw)
        except (ValueError, RecursionError):
            raise Rule("模型未返回完整的查询参数，请重试",502,"MODEL_TOOL_ARGUMENTS") from None
        need(isinstance(args, dict), "模型返回的查询参数需为对象",502,"MODEL_TOOL_ARGUMENTS")
        calls.append(("call", {"name": name, "arguments": args}))
    return calls


class UnexpectedCalls(Rule):
    """The provider sent a native tool call during a text-only response."""
    def __init__(self,names):
        super().__init__("本轮只接受文字结论，模型又请求了工具。",502)
        self.names=names


class PublicText:
    """Forward public content only, including across chunk boundaries.

    Compatible endpoints sometimes embed a hidden block in content instead of
    using the separate reasoning field. Never emit or store those blocks.
    """
    tags=("think","thinking","reasoning","analysis")
    marker=re.compile(r"<\s*(/?)\s*(think|thinking|analysis|reasoning)(?:\s+[^>]*)?>",re.I)

    def __init__(self):
        self.depth=0
        self.hold=""

    def feed(self,text,final=False):
        text=self.hold+text
        self.hold=""
        output=[]
        pos=0
        for match in self.marker.finditer(text):
            if not self.depth:output.append(text[pos:match.start()])
            if match[1]:self.depth=max(0,self.depth-1)
            else:self.depth+=1
            pos=match.end()
        tail=text[pos:]
        cut=tail.rfind("<")
        if cut>=0 and ">" not in tail[cut:]:
            fragment=tail[cut:]
            part=fragment[1:].strip().lstrip("/").strip().casefold()
            if any(tag.startswith(part) or (part.startswith(tag) and part[len(tag):len(tag)+1].isspace())
                   for tag in self.tags):
                need(len(fragment)<1024,"模型响应中的标记不完整",502)
                if not final:self.hold=fragment
                tail=tail[:cut]
        if not self.depth:output.append(tail)
        return "".join(output)


class PublicUpdate:
    """Optional user-facing one-line announcement in ordinary content.

    Only public, already filtered message.content reaches this parser. A model
    may also skip the announcement and stream normal answer text immediately.
    """
    marker = "【进度】"

    def __init__(self):
        self.mode="start"
        self.prefix=""

    def feed(self,text,*,final=False):
        if self.mode=="start":
            text=self.prefix+text
            self.prefix=""
            stripped=text.lstrip()
            if stripped.startswith(self.marker):
                text=stripped[len(self.marker):]
                self.mode="note"
            elif not final and len(text)<80 and self.marker.startswith(stripped):
                self.prefix=text
                return
            else:
                self.mode="answer"
        if self.mode=="note":
            line,sep,text=text.partition("\n")
            if line.rstrip("\r"):yield "progress",line.rstrip("\r")
            if not sep:return
            self.mode="answer"
        if text:yield "text",text


async def stream(provider, model, messages, tools=None, *, streaming=True, meta=None, stream_reasoning=False):
    """Yield text immediately. Validate every tool call before emitting any of them."""
    base = admin.validate_base_url(provider.base_url, http_approval=provider.base_url)
    headers = {"Accept": "text/event-stream, application/json" if streaming else "application/json",
               "Accept-Encoding": "identity"}
    if provider.key_cipher:
        try:
            key = config.decrypt(provider.key_cipher)
        except Exception:
            raise Rule("无法读取模型密钥，请管理员重新配置", 502) from None
        need(key.isascii() and key.isprintable() and " " not in key, "请管理员核对密钥格式", 502)
        headers["Authorization"] = "Bearer " + key
    body = {"model": model, "messages": messages, "stream": streaming}
    if tools:
        body.update(tools=tools, tool_choice="auto")
    allowed = {t["function"]["name"] for t in tools or []}
    calls = {}
    tool_chars=0
    reasoning_parts=[]
    last_usage=None
    public=PublicText()
    public_progress=PublicText()
    update=PublicUpdate()
    complete = has_text = False
    try:
        deadline = asyncio.get_running_loop().time() + TOTAL_SECONDS
        async with AsyncExitStack() as stack:
            client = await stack.enter_async_context(httpx.AsyncClient(
                timeout=httpx.Timeout(READ_SECONDS, connect=10), trust_env=False, follow_redirects=False))
            async with asyncio.timeout_at(deadline):
                response = await stack.enter_async_context(client.stream(
                    "POST", base + "/chat/completions", headers=headers, json=body))
            try:
                _status(response.status_code, streaming or bool(tools) or response.status_code in (400,422))
            except Unsupported as exc:
                # Only an explicit capability mismatch warrants a second metered call.
                if exc.status in (400,422):
                    sample = b""
                    async with asyncio.timeout_at(deadline):
                        async for part in response.aiter_bytes():
                            sample += part[:4096-len(sample)]
                            if len(sample)>=4096:break
                    message = sample.decode("utf-8","ignore").lower()
                    try:message=json.dumps(json.loads(message),ensure_ascii=False)
                    except ValueError:pass
                    if over_context(message):raise context_limit() from None
                    if "reasoning_content" in message and any(t in message for t in ("required","must","missing","缺少","必须")):
                        # Some models require retaining private provider reasoning to
                        # continue tool messages. Re-answer from verified public facts.
                        exc.option="messages"
                    if any(h in message for h in ("unsupported","not support","does not allow","not available",
                            "unrecognized","not permitted","unknown parameter","不支持","不可用")):
                        if tools and any(h in message for h in ("tool","function","工具")):exc.option="tools"
                        elif streaming and ("stream" in message or "流式" in message):exc.option="stream"
                if not (streaming or tools):_status(exc.status,False)
                raise
            async for frame in _frames(response, deadline):
                if frame is _END:
                    complete = True
                    break
                if isinstance(frame,dict) and frame.get("error"):
                    if _timeout_frame(frame["error"]):raise model_timeout()
                    if over_context(str(frame["error"])[:4096]):raise context_limit()
                need(isinstance(frame, dict) and not frame.get("error"), "模型服务返回异常，请重试", 502)
                if frame.get("usage"):
                    parsed_usage = parse_usage(frame.get("usage"))
                    if parsed_usage is not None:
                        last_usage = parsed_usage
                choices = frame.get("choices") or []
                if not choices:  # Usage-only or heartbeat frame.
                    continue
                choice = choices[0]
                finish = choice.get("finish_reason")
                if finish:
                    if finish=="length":
                        raise Rule("当前模型提前结束了输出，本次未完成的工具请求不会执行。",502,"OUTPUT_LIMIT")
                    need(finish in ("stop", "tool_calls"), "模型回复被截断或拦截，请调整问题后重试", 502)
                    complete = True
                message = choice.get("delta") or choice.get("message") or {}
                # Capture reasoning in-memory when caller passes meta (for multi-turn
                # tool_calls replay on reasoning models) and optionally stream live
                # thinking chunks to the step timeline when stream_reasoning=True.
                rc = message.get("reasoning_content") or message.get("reasoning")
                if isinstance(rc, str) and rc:
                    if meta is not None:
                        reasoning_parts.append(rc)
                    if stream_reasoning:
                        yield "thinking", rc
                # Only an explicit, display-ready progress channel is public.
                # Never forward the provider's private reasoning fields.
                progress=message.get("public_progress")
                if isinstance(progress,str) and progress:
                    # Progress and answer fragments can interleave. An unfinished
                    # tag in one channel must never affect visibility in the other.
                    note=public_progress.feed(progress)
                    if note:yield "progress",note
                content = message.get("content")
                if content:
                    need(isinstance(content, str), "模型返回的文字格式有误", 502)
                    visible=public.feed(content)
                    if visible:
                        for kind,part in update.feed(visible):
                            has_text = has_text or (kind=="text" and bool(part.strip()))
                            yield kind,part
                if message.get("tool_calls"):
                    _append_calls(calls, message["tool_calls"])
                    tool_chars+=sum(len((c.get("function") or {}).get("arguments") or "")+1
                                    for c in message["tool_calls"])
                    need(tool_chars<=MAX_ARGUMENTS*2,"模型返回的工具数据包过长，尚未执行。",502,"MODEL_PACKET_LIMIT")
                # A terminal choice already includes its last delta. Waiting for a
                # separate usage frame, [DONE] or EOF can time out on an idle proxy.
                if complete:break
        need(complete, "模型连接提前中断，请重试", 502)
        tail=public.feed("",final=True)
        for kind,part in update.feed(tail,final=True):
            has_text=has_text or (kind=="text" and bool(part.strip()))
            yield kind,part
        need(has_text or calls, "模型未返回可用内容", 502,"EMPTY_COMPLETION")
        if meta is not None:
            if reasoning_parts:
                meta["reasoning_content"] = "".join(reasoning_parts)
            if last_usage is not None:
                meta["usage"] = last_usage
        for item in _complete_calls(calls, allowed):
            yield item
    except (httpx.TimeoutException, TimeoutError):
        raise model_timeout() from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise Rule("连接模型服务失败，请检查服务地址和证书", 502) from None
    except (IndexError, KeyError, ValueError, TypeError, AttributeError, RecursionError):
        raise Rule("响应不符合聊天接口格式，请核对模型配置", 502) from None
