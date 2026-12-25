"""Use fixed GitHub HTTPS endpoints for repositories, and the checked web transport for other public URLs."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit

import httpx

from . import skill_packages as packs, web_tools
from .core import Rule, need


def fetch(url: str):
    try:
        return web_tools._request(url)[1]
    except httpx.HTTPError:
        raise Rule("未能下载技能，请检查公开地址或改为上传 ZIP。", 422, "SKILL_DOWNLOAD") from None


def github_fetch(url):
    """No ambient auth, redirect, or user-controlled origin, including on desktop proxy networks."""
    parsed = urlsplit(url)
    need(parsed.scheme == "https" and parsed.netloc in {"api.github.com", "raw.githubusercontent.com"}
         and not parsed.fragment, "GitHub 来源无效。", 422, "SKILL_DOWNLOAD")
    try:
        with httpx.stream("GET", url, timeout=15.0, trust_env=False, follow_redirects=False) as response:
            response.raise_for_status()
            result = bytearray()
            for part in response.iter_bytes(65536):
                need(len(result) + len(part) <= packs.MAX_UPLOAD, "单个文件超过 6 MB。")
                result.extend(part)
            return httpx.Response(200, content=bytes(result))
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (403, 429):
            raise Rule("GitHub 暂时限流。", 429, "GITHUB_RATE") from None
        raise Rule("请确认仓库、分支和文件路径有效。", 422, "SKILL_DOWNLOAD") from None
    except httpx.HTTPError:
        raise Rule("无法读取 GitHub 文件，请确认仓库公开且链接有效，或改用 ZIP。", 422, "SKILL_DOWNLOAD") from None


def repository_zip(repo: str, ref: str, prefix: str):
    """GitHub's public archive is independent of its anonymous REST API quota."""
    url = f"https://codeload.github.com/{repo}/zip/{ref}"
    try:
        with httpx.stream("GET", url, timeout=30.0, trust_env=False, follow_redirects=False) as response:
            response.raise_for_status()
            data = bytearray()
            for part in response.iter_bytes(65536):
                need(len(data) + len(part) <= 64 * 1024**2, "仓库较大，请上传所选目录的 ZIP。")
                data.extend(part)
    except httpx.HTTPError:
        raise Rule("GitHub 归档暂时不可用，请提供具体的 ZIP 或 Markdown。", 422, "SKILL_DOWNLOAD") from None
    return packs.unpack_zip(data, repository=(ref, prefix))


def github(path: str):
    parts = path.strip("/").removesuffix(".git").split("/")
    need(len(parts) >= 2 and all(re.fullmatch(r"[a-zA-Z0-9_.-]+", p) and p not in (".", "..")
                                 for p in parts[:2]), "请提供 GitHub 仓库或技能目录链接。")
    repo = "/".join(parts[:2])
    branch = "HEAD"
    prefix = ""
    if len(parts) > 2:
        need(len(parts) >= 4 and parts[2] in ("tree", "blob"), "请选择 GitHub 目录、Markdown 或 ZIP 下载地址。")
        branch = quote(packs.safe_path(parts[3]), safe="")
        prefix = "/".join(parts[4:])
        if parts[2] == "blob":
            if PurePosixPath(prefix).name.lower() != "skill.md":
                filename = PurePosixPath(packs.safe_path(prefix)).name
                need(filename.lower().endswith(".md"), "请选择 Markdown 文件或技能目录。")
                return [(filename, github_fetch(f"https://raw.githubusercontent.com/{repo}/{branch}/{quote(prefix)}").content)]
            prefix = prefix.rpartition("/")[0]
        if prefix:
            prefix = packs.safe_path(prefix) + "/"
    api = f"https://api.github.com/repos/{repo}"
    try:
        commit = branch if re.fullmatch("[a-f0-9]{40}", branch) else github_fetch(f"{api}/commits/{branch}").json().get("sha", "")
        need(re.fullmatch("[a-f0-9]{40}", commit), "未能确认仓库版本。")
        tree = github_fetch(f"{api}/git/trees/{commit}?recursive=1").json()
    except Rule as exc:
        if exc.code == "GITHUB_RATE":
            return repository_zip(repo, branch, prefix)
        raise
    except ValueError:
        raise Rule("未能读取 GitHub 技能目录，请上传 ZIP。") from None
    need(not tree.get("truncated") and re.fullmatch("[a-f0-9]{40}", tree.get("sha", "")),
         "技能目录不完整，请上传所选文件夹。")
    selected = {}
    for item in tree.get("tree", ()):
        if item["type"] != "blob" or not item["path"].startswith(prefix):
            continue
        path = packs.safe_path(item["path"][len(prefix):])
        if not packs.skip(path) and item.get("mode") in ("100644", "100755"):
            selected[path] = int(item["size"]), item.get("sha", "")
    need(selected and any(k.lower().endswith(".md") for k in selected), "未找到包含 Markdown 的技能目录。")
    need(len(selected) <= packs.MAX_FILES and sum(size for size, _ in selected.values()) <= packs.MAX_UPLOAD,
         "仓库内容较多，请提供具体技能的目录链接或 ZIP。")
    root = f"https://raw.githubusercontent.com/{repo}/{commit}/" + quote(prefix)
    def read(path):
        size, expected = selected[path]
        data = github_fetch(root + quote(path)).content
        actual = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False).hexdigest()
        need(len(data) == size and actual == expected, "技能文件不完整，请重新下载。")
        return path, data

    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(read, selected))


def download(url: str) -> list[tuple[str, bytes]]:
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise Rule("请核对技能地址。") from None
    need(not (parsed.username or parsed.password or parsed.query or parsed.fragment)
         and parsed.scheme in ("http", "https") and parsed.hostname,
         "请使用不带密钥或登录参数的公开技能地址。")
    path = unquote(parsed.path)
    if parsed.hostname == "github.com" and not path.lower().endswith(".zip"):
        return github(path)
    filename = PurePosixPath(path).name
    data = (github_fetch(url) if parsed.netloc == "raw.githubusercontent.com"
            and parsed.scheme == "https" else fetch(url)).content
    if data.startswith(b"PK\x03\x04"):
        return [("skill.zip", data)]
    need(filename.lower().endswith(".md") and not data.lstrip().lower().startswith((b"<!doctype", b"<html")),
         "请提供 Markdown 原文链接、GitHub 技能目录或 ZIP。")
    return [(filename, data)]
