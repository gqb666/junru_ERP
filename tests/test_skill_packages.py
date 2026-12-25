"""Synthetic Studio uploads and round-trips. Never import an uploaded module on the host."""
import io
import stat
import zipfile

import pytest
from backend import db, skill_packages as packages
from backend.core import Rule
from backend.models import Draft
from test_agent import ask, fn, post, provider
from test_agent_space import assets, change, save

BODY = "---\nname: 合同核对\ndescription: 核对合同交期\nmetadata:\n  type: local\n---\n\n# 交付计划\n见 references/交期.md。"


def zipped(items):
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for key, content in items:
            archive.writestr(key, content)
    return target.getvalue()


def sample():
    return [("示例/SKILL.md", BODY.encode()), ("示例/references/交期.md", "使用签收日期".encode()),
            ("示例/scripts/check.py", b'raise AssertionError("never auto-run")'),
            ("示例/resources/logo.png", bytes(range(256))), ("示例/.env", b"ignored")]


def preview(web, files, entry="", status=200):
    result = web.c.post("/api/personal/skill-package", files=[("files", pair) for pair in files],
                        data={"entry":entry})
    assert result.status_code == status, result.text[:150]
    return result.json()


def form(prepared):
    return {k: prepared[k] for k in ("name", "description", "content", "package")} | dict(kind="skill")


@pytest.mark.parametrize("method", ["zip", "directory"])
def test_preview_edit_copy_reference_and_channel(web, provider, method):
    web.use("S01")
    items = sample()
    data = preview(web, items if method == "directory" else [("技能.zip", zipped(items))])
    skill = data["skill"]
    assert data["entries"] == ["示例/SKILL.md"]
    assert skill["name"] == "合同核对" and skill["description"] == "核对合同交期"
    assert skill["resources"] == ["references/交期.md", "resources/logo.png", "scripts/check.py"]
    assert "使用签收日期" not in str(data)
    assert not assets(web)
    saved = save(web, form(skill))
    key = saved["id"]
    assert assets(web)[key]["resources"] == skill["resources"]
    assert "package" not in assets(web)[key]
    export_url = "/api/personal/skill-package/" + key + "?version=" + str(saved["version"])
    download = web.c.get(export_url)
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as package:
        assert set(package.namelist()) == set(skill["resources"]) | {"SKILL.md"}
        assert package.read("resources/logo.png") == bytes(range(256))
        assert "交付计划" in package.read("SKILL.md").decode()
    with db.Session() as s:
        row = s.get(Draft, key)
        assert "使用签收日期" not in str(row.result)
        assert packages.resources(row.actor_id, row.result["package"])["resources/logo.png"] == bytes(range(256))
    edited = save(web, dict(kind="skill", name="交期核对", id=key, version=saved["version"],
                            content="更新交期说明"))
    provider.reply(fn("read_skill_file", id=key, path="references/交期.md"))
    provider.reply("用签收日期。")
    ask(web, "核对交期", skill=key)
    assert "更新交期说明" in provider.requests[0]["messages"][0]["content"]
    assert "references/交期.md" in provider.requests[0]["messages"][0]["content"]
    assert "使用签收日期" not in str(provider.requests[0])
    assert provider.facts()[0]["data"]["content"] == "使用签收日期"
    web.use("S02")
    assert key not in assets(web)
    assert web.c.get(export_url).status_code == 403
    save(web, form(skill), 403)
    copied = dict(kind="skill", name="个人复本", content="参考交期", copy_from=key, copy_version=edited["version"])
    save(web, copied, 403)
    web.use("S01")
    shared = change(web, edited, "skill", "share")
    web.use("S02")
    copy = save(web, copied | {"copy_version":shared["version"]})
    assert assets(web)[copy["id"]]["resources"] == skill["resources"]
    web.use("S01")
    change(web, shared, "skill", "delete")
    web.use("S02")
    provider.reply(fn("read_skill_file", id=copy["id"], path="references/交期.md"))
    provider.reply("已核对")
    ask(web, "复核")
    assert provider.facts()[0]["data"]["content"] == "使用签收日期"


def test_multiple_skills_and_ordinary_md_no_front_matter(web):
    items = sample() + [("extra/SKILL.md", b"# Example\nGuide"), ("extra/hello.md", b"OK")]
    result = preview(web, [("skills.zip", zipped(items))], "extra/SKILL.md")
    assert len(result["entries"]) == 2
    assert result["skill"]["name"] == "Example" and result["skill"]["resources"] == ["hello.md"]
    simple = preview(web, [("新建/岗位.md", "核对所有明细".encode())])["skill"]
    assert simple["name"] == "岗位" and not simple["resources"]
    raw = "# 文档整理\n" + "按日期和订单号分组。\n" * 4600
    long_item = preview(web, [("long.md", raw.encode())])["skill"]
    key = save(web, form(long_item))["id"]
    assert assets(web)[key]["content"] == raw.strip()
    with db.Session() as s:
        row = s.get(Draft, key)
        assert len(row.payload_enc) < 64000 and "按日期" not in str(row.result)


@pytest.mark.parametrize("path", ["../a.md", "/etc/a.md", "C:/data.md", "a/../c.md", "x\\y.md", "a//b.md",
                                   "./SKILL.md", "a/./b.md"])
def test_package_paths_rejected(path):
    with pytest.raises(Rule):
        raw = zipped([(path, b"text")])
        # ZipInfo normalizes Windows separators while constructing the test archive.
        if "\\" in path:
            raw = raw.replace(path.replace("\\", "/").encode(), path.encode())
        packages.preview([("a.zip", raw)], "test")


def test_link_bad_zip_no_markdown_ambiguous_and_size(monkeypatch):
    link = zipfile.ZipInfo("a/link")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    for data in [b"not a zip", zipped([(link, b"test"), ("a/main.md", b"text")]),
                 zipped([("a/info.txt", b"text")]), zipped([("A.md", b"x"), ("a.md", b"y")])]:
        with pytest.raises(Rule):
            packages.preview([("data.zip", data)], "test")
    monkeypatch.setattr(packages, "MAX_UNPACKED", 400)
    with pytest.raises(Rule):
        packages.preview([("large.zip", zipped([("a.md", b"test" * 1000)]))], "test")
    with pytest.raises(Rule):
        packages.resources("S01", "not-the-signed-package")


def test_agent_imports_zip_and_reads_without_resending(web, provider):
    uploaded = web.c.post("/api/work/upload", files={"file":("skill.zip", zipped(sample()))})
    assert uploaded.status_code == 200
    provider.reply(fn("import_skill", attachment=1))
    provider.reply("已导入。")
    result = ask(web, "导入附件中的技能", file_ids=[uploaded.json()["file_id"]], access_mode="full")
    fact = provider.facts()[0]
    assert fact["success"], fact
    key = fact["data"]["id"]
    assert assets(web)[key]["name"] == "合同核对"
    provider.reply(fn("search_capabilities", query="合同核对"))
    provider.reply(fn("read_skill_file", id=key, path="references/交期.md"))
    provider.reply("已读取。")
    ask(web, "继续看配套资料", thread_id=result["thread_id"])
    assert any(item["id"] == key and item["name"] == "read_skill_file"
               for item in provider.facts()[0]["data"]["items"] if item["kind"] == "skill")
    assert provider.facts()[1]["data"]["content"] == "使用签收日期"


def test_agent_import_requires_one_approval_unless_fully_authorized(web, provider):
    provider.reply(fn("import_skill", markdown=BODY))
    events = post(web, "添加技能")
    approval = next(e for e in events if e["type"] == "approval_required")
    assert approval["tool_name"] == "import_skill"
    assert BODY not in str(approval) and not assets(web)
    provider.reply("已完成。")
    request = dict(thread_id=approval["thread_id"], approval_id=approval["approval_id"])
    result = ask(web, "添加技能", **request)
    assert result["type"] == "done" and len(assets(web)) == 1
    post(web, "添加技能", 409, **request)
    assert len(assets(web)) == 1


def test_github_directory_fetch_uses_commit_and_saves_references(web, provider, monkeypatch):
    import httpx
    from backend import skill_sources
    import hashlib
    repo = "test/guide"
    commit = "2" * 40
    paths = []
    files = {"guide/SKILL.md": BODY.encode(), "guide/references/交期.md": b"demo",
             "sibling/unrelated.md": b"no"}
    def fetch(url):
        paths.append(url)
        request = httpx.Request("GET", url)
        if url.endswith("/commits/main"):
            return httpx.Response(200, json=dict(sha=commit), request=request)
        if url.endswith("/git/trees/" + commit + "?recursive=1"):
            tree = [dict(type="blob", mode="100644", path=k, size=len(v),
                         sha=hashlib.sha1(b"blob " + str(len(v)).encode() + b"\0" + v, usedforsecurity=False).hexdigest())
                    for k, v in files.items()]
            return httpx.Response(200, json=dict(sha="3"*40, tree=tree), request=request)
        from urllib.parse import unquote
        return httpx.Response(200, content=files[unquote(url.split(commit + "/")[1])], request=request)
    monkeypatch.setattr(skill_sources, "github_fetch", fetch)
    provider.reply(fn("import_skill", url=f"https://github.com/{repo}/tree/main/guide"))
    provider.reply("已安装。")
    ask(web, "安装公开技能", access_mode="full")
    assert len(paths) == 4 and all("sibling" not in url for url in paths)
    assert provider.facts()[0]["data"]["resources"] == ["references/交期.md"]


def test_github_rate_fallback_only_reads_selected_folder(monkeypatch):
    import httpx
    from backend import skill_sources
    commit = "e" * 40
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.comment = commit.encode()
        archive.writestr("repo/other/ignored.md", "other")
        archive.writestr("repo/guides/one/SKILL.md", BODY)
        archive.writestr("repo/guides/one/refs/check.txt", "local")
    def stream(method, url, **kwargs):
        from contextlib import nullcontext
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        status = 403 if "api.github.com" in url else 200
        return nullcontext(httpx.Response(status, request=httpx.Request("GET",url), content=raw.getvalue()))
    monkeypatch.setattr(skill_sources.httpx, "stream", stream)
    from_gh = skill_sources.download("https://github.com/demo/demo/tree/" + commit + "/guides/one")
    assert {file for file, _ in from_gh} == {"SKILL.md", "refs/check.txt"}
    with pytest.raises(Rule):
        skill_sources.download("https://github.com/demo/demo/tree/" + ("c"*40) + "/guides/one")
    with pytest.raises(Rule):
        skill_sources.github_fetch("https://example.org/repo/demo")


def test_skill_resources_in_project_are_opt_in_and_actor_checked(web,provider,monkeypatch):
    from test_access_mode import shell_stub
    import base64
    jobs = shell_stub(monkeypatch)
    prepared = preview(web,sample())["skill"]
    key = save(web,form(prepared))["id"]
    command = fn("project_shell",command="python skill/scripts/check.py",skill_id=key)
    provider.reply(command)
    assert any(event["type"]=="approval_required" for event in post(web, "执行技能脚本"))
    assert not jobs
    provider.reply(command)
    provider.reply("已运行")
    ask(web,"执行技能脚本",access_mode="full")
    assert len(jobs) == 1 and not jobs[0]["network"]
    assert set(jobs[0]["skill_files"]) == {"SKILL.md",*prepared["resources"]}
    assert base64.b64decode(jobs[0]["skill_files"]["resources/logo.png"]) == bytes(range(256))
    assert "check.py" not in jobs[0]["files"]
    web.use("S01")
    provider.reply("核对可用命令")
    ask(web,"查看命令",access_mode="full")
    assert "project_shell" not in provider.tools()
