"""Private revisions attached to the original encrypted turn.

The saved answer and references are immutable. Edits are never forwarded to
a provider, used by task replay, or interpreted as instructions automatically.
"""
import json

from . import chat, config
from .core import need, only, txt
from .models import Draft, now

BLOCK = "response_edits_v1"


def revisions(session, req, turn, shop, change=None):
    message = chat.visible_reply(session, req, turn, shop)
    need(not message.get("retryable"), "该条消息暂时无法编辑。", 409)
    doc = session.get(Draft, turn)
    block = (doc.result or {}).get(BLOCK)
    versions = json.loads(config.decrypt(block)) if block else []
    if change is not None:
        only(change, ("base", "text", "key"))
        key = txt(change.get("key"), "请求号", 96)
        body = change.get("text")
        need(isinstance(body, str) and body.strip() and len(body) <= chat.agent_flow.MAX_ANSWER,
             "请填写修订内容，单版不超过 512K 个字符。")
        base = change.get("base")
        need(type(base) is int and base >= 0, "请核对修订版本。")
        prior = next((v for v in versions if v["key"] == key), None)
        if prior:
            need(prior["text"] == body and prior["base"] == base, "该请求已提交其他修订。",409,"CONFLICT")
        else:
            need(base == len(versions), "另一窗口已保存了新版本。请先重新载入。",409,"STALE_VERSION")
            if body != (versions[-1]["text"] if versions else message["answer"]):
                versions.append(dict(text=body, key=key, base=base, at=now()))
                doc.result = (doc.result or {}) | {BLOCK:config.encrypt(config.serialize(versions))}
                doc.version+=1
    return {"versions":[dict(at=doc.created_at,text=message["answer"]),
                        *[dict(at=v["at"],text=v["text"]) for v in versions]]}
