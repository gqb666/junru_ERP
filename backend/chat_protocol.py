"""Keep provider control packets out of public SSE, stored replies, and conversation memory."""
from __future__ import annotations

import json
import re
from xml.etree import ElementTree

from .core import Rule

# Some OpenAI-compatible gateways return a whole DeepSeek tool envelope in
# message.content. Accept it only as a complete, standalone, typed message from
# the model while tool selection is enabled. Never scan user text for commands.
_MARKER = re.compile(r"(?:[<＜]|&lt;)\s*/?\s*[|｜]+\s*DSML", re.I)
_OPEN = re.compile(r"[<＜]\s*(/?)\s*[|｜]+\s*DSML\s*[|｜]+\s*(?=[a-z_])", re.I)
# One complete structured response, including multi-sheet workbook cells.
MAX_PACKET_CHARS = 2 * 1024 * 1024
# A model can leak an internal execution recipe without using the provider's
# DSML envelope.  The common failure mode is a streamed fenced shell/Python
# block containing a heredoc or an office-document save call.  Such text is a
# control packet in this product, not a user-facing answer.  Keep the matcher
# narrow enough that ordinary prose and short code examples remain valid.
_CONTROL_LEAK = re.compile(
    r"(?:【动作】|执行项目\s*Shell|```json\s*\{\s*['\"]command['\"]|"
    r"```(?:bash|sh|shell|python|python3|py)\b[\s\S]{0,4096}"
    r"(?:\bcat\s+>>?\s+[^\n`]+|\bpython3?\s+[^\n`]*(?:\.py|build_|generate_)|"
    r"\b(?:from|import)\s+docx\b|\b(?:Document|Presentation)\s*\(|"
    r"\.(?:save|savefig)\s*\(|\bpip\s+install\b))",
    re.I,
)


class ProtocolError(Exception):
    """The packet is not a valid call. Its content must never be echoed."""


def contains_packet(text: str) -> bool:
    return isinstance(text,str) and bool(_MARKER.search(text))


def _possible_prefix(tail: str) -> bool:
    # Hold a partial delimiter at the end of a chunk. Release ordinary text,
    # including '< 5', as soon as it can no longer start a control packet.
    compact = ''.join(tail.casefold().split()).replace('＜','<').replace('｜','|')
    compact = re.sub(r'\|+', '|', compact)
    return any(prefix.startswith(compact) for prefix in ('<|dsml','</|dsml','&lt;|dsml','&lt;/|dsml'))


class ModelContent:
    def __init__(self):
        self.hold = ""
        self.packet = ""
        self.has_prose = False
        self.recent = ""

    def feed(self, text: str) -> str:
        # Keep enough of a fenced block for a command that arrives in later
        # stream frames.  The buffer is bounded and never persisted.
        self.recent=(self.recent+text)[-4096:]
        # Tool plans and shell payloads belong in execution details. If a
        # provider starts emitting them as answer prose, reject the response
        # so the graph retries or falls back to verified facts instead of
        # storing internal command text as the user-facing answer.
        if _CONTROL_LEAK.search(self.recent):
            raise ProtocolError
        if self.packet:
            self.packet += text
            if len(self.packet) > MAX_PACKET_CHARS:
                raise ProtocolError
            return ""
        text = self.hold + text
        self.hold = ""
        start = _MARKER.search(text)
        if start:
            self.packet = text[start.start():]
            if len(self.packet) > MAX_PACKET_CHARS:
                raise ProtocolError
            text = text[:start.start()]
        else:
            pos = max(text.rfind('<'), text.rfind('＜'), text.rfind('&'))
            if pos >= 0 and _possible_prefix(text[pos:]):
                if len(text) - pos > 128:
                    raise ProtocolError
                self.hold, text = text[pos:], text[:pos]
        self.has_prose |= bool(text.strip())
        return text

    def finish(self, enabled: set[str], native: bool) -> list[tuple[str, object]]:
        if native:
            # The provider may emit the same call twice in two formats.
            return []
        if self.packet:
            if self.has_prose or not enabled:
                raise ProtocolError
            return [('call', call) for call in _decode(self.packet, enabled)]
        if self.hold:
            if any(ch in self.hold for ch in '|｜'):
                raise ProtocolError
            return [('text', self.hold)]
        return []


def _decode(packet: str, enabled: set[str]) -> list[dict]:
    def require(ok):
        if not ok:
            raise ProtocolError

    # Strip only the protocol delimiter. Reject ordinary tags, DTDs, comments,
    # nested tags, duplicate parameter names and free text around requests.
    require(all(_OPEN.match(packet, m.start()) for m in re.finditer(r'[<＜]', packet)))
    try:
        root = ElementTree.fromstring(_OPEN.sub(r'<\1', packet).replace('＞','>'))
    except (ElementTree.ParseError, ValueError):
        raise ProtocolError from None
    require(root.tag in ('calls','function_calls','tool_calls') and not root.attrib)
    # The stream already bounds packet bytes. All transports share the same
    # per-turn execution budget in the chat graph, including multi-call batches.
    require(not (root.text or '').strip() and len(root)>0)
    out = []
    for node in root:
        require(node.tag == 'invoke' and set(node.attrib) == {'name'} and len(node) <= 48)
        require(not (node.text or '').strip() and not (node.tail or '').strip())
        name = node.attrib['name']
        if name not in enabled:
            raise Rule("模型请求了未开放的查询工具。", 403)
        args = {}
        for param in node:
            require(param.tag == 'parameter' and not len(param) and not (param.tail or '').strip())
            require(set(param.attrib) in ({'name'}, {'name','string'}))
            key = param.attrib['name']
            require(re.fullmatch(r'[a-z][a-z0-9_]{0,63}', key) and key not in args)
            raw = param.text or ''
            mode = param.get('string', 'true')
            require(mode in ('true','false'))
            if mode == 'false':
                try:
                    raw = json.loads(raw)
                except (ValueError, RecursionError):
                    raise ProtocolError from None
                # Store filters and chart input are arrays on the native
                # interface too. Only accept typed string lists and table
                # cells here; the selected tool's schema is checked again.
                primitive=type(raw) in (int,bool,str,type(None))
                labels=key in ("stores","columns") and type(raw) is list and all(type(v) is str for v in raw)
                rows=key=="rows" and type(raw) is list and all(
                    type(r) is list and all(type(v) in (str,int,float,type(None)) for v in r) for r in raw)
                require(primitive or labels or rows)
            args[key] = raw
        out.append({"name": name, "arguments": args})
    return out
