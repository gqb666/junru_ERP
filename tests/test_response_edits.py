"""Editing an answer preserves history, access rules and the provider's view."""
import json

from backend import chat, db, response_edits
from backend.models import Draft, uid
from test_agent import ask, provider
from test_agent_space import AGENT, save


def url_for(first):
    return "chat/revisions/" + first["turn_id"]


def test_private_revisions_are_encrypted_idempotent_and_separate_from_the_answer(web, provider):
    provider.reply("原始答复。")
    first = ask(web, "核对交货时间")
    url = url_for(first)
    change = {"text": "专供内部修订的订单备忘", "base": 0, "key": uid()}
    saved = web.post(url, change)
    assert [v["text"] for v in saved["versions"]] == ["原始答复。", change["text"]]
    assert web.post(url, change) == saved
    assert web.post(url, change | {"text": "同一个请求号，另一份内容"}, 409)["code"] == "CONFLICT"
    assert web.post(url, change | {"key": uid()}, 409)["code"] == "STALE_VERSION"
    assert web.c.get("/api/" + url).json() == saved
    with db.Session() as session:
        doc = session.get(Draft, first["turn_id"])
        assert response_edits.BLOCK in doc.result
        assert change["text"] not in json.dumps(doc.result, ensure_ascii=False)
        assert change["text"] not in doc.payload_enc
    history = web.c.get("/api/chat/history").json()
    msg = history["threads"][0]["messages"][0]
    assert msg["turn_id"] == first["turn_id"] and msg["answer"] == "原始答复。"
    assert change["text"] not in str(history)
    provider.reply("核对过了。")
    ask(web, "刚才的答复是什么", thread_id=first["thread_id"])
    assert change["text"] not in str(provider.requests)
    assert "原始答复。" in str(provider.requests[-1])
    web.post("chat/delete", {"id": first["thread_id"]})
    assert web.c.get("/api/" + url).status_code == 404
    web.post(url, change, 404)


def test_revisions_require_the_original_actor_assistant_channel_and_visible_refs(web, provider):
    profile = save(web, AGENT)["id"]
    provider.reply("原稿。")
    first = ask(web, "起草说明", profile=profile)
    endpoint = "/api/" + url_for(first)
    scoped = endpoint + "?profile=" + profile
    change = {"base": 0, "text": "一份新稿件。", "key": uid()}
    assert web.c.get(endpoint).status_code == 404
    assert web.c.post(endpoint, json=change).status_code == 404
    assert web.c.get(scoped + "&shop=true").status_code == 403
    assert web.c.post(scoped, json=change).status_code == 200
    web.use("S01")
    assert web.c.get(scoped).status_code in (403, 404)
    assert web.c.post(scoped, json=change).status_code in (403, 404)
    web.launch()
    with db.Session.begin() as session:
        doc = session.get(Draft, first["turn_id"])
        msg = chat.decode_turn(doc.payload_enc)
        msg["references"] = [["client", uid()]]
        doc.payload_enc = chat.encode_turn(msg)
    assert web.c.get(scoped).status_code == 404
    assert web.c.post(scoped, json=change).status_code == 404
