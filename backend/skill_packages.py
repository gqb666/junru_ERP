"""Personal skill packages. Preview in memory and bind the encrypted resources to their owner."""
from __future__ import annotations

import base64
import io
import json
import re
import stat
import unicodedata
import zipfile
import zlib
from pathlib import PurePosixPath

import yaml
from cryptography.fernet import InvalidToken

from . import config
from .core import Rule, need, txt

MAX_UPLOAD = 20 * 1024 * 1024
MAX_UNPACKED = 40 * 1024 * 1024
MAX_FILES = 600
MAX_BODY = 120_000
MAX_TICKET = 16_000_000
IGNORED = {"__macosx", ".ds_store", "thumbs.db", ".git", "node_modules", ".venv", "__pycache__"}
PRIVATE = {".env", ".npmrc", ".pypirc", ".netrc", "id_rsa", "id_ed25519", ".ssh", ".aws"}


def safe_path(value: str) -> str:
    name = unicodedata.normalize("NFC", txt(value, "文件路径", 350))
    parts = name.split("/")
    need(not re.search(r'[\\:\x00-\x1f]', name) and all(p and p.strip(" .") for p in parts),
         "技能包中有无效路径。请移除绝对路径、反斜杠或上级目录。")
    return name


def skip(path: str) -> bool:
    parts = path.casefold().split("/")
    return (bool((IGNORED | PRIVATE).intersection(parts)) or parts[-1].startswith(("._", ".env."))
            or parts[-1].endswith((".pem", ".p12", ".key", ".pfx")))


def unpack_zip(raw: bytes, *, repository=None) -> list[tuple[str, bytes]]:
    need(0 < len(raw) <= (64 * 1024**2 if repository else MAX_UPLOAD), "ZIP 文件须在 20 MB 以内。")
    files = []
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            need(len(archive.infolist()) <= (30000 if repository else MAX_FILES * 2), "压缩包目录项过多。")
            if repository:
                version, prefix = repository
                need(re.fullmatch(rb"[0-9a-f]{40}", archive.comment), "无法确认 GitHub 压缩包版本。")
                if re.fullmatch(r"[0-9a-f]{40}", version):
                    need(archive.comment == version.encode(), "GitHub 压缩包版本与指定版本不一致。")
            for entry in archive.infolist():
                raw_path = entry.orig_filename.removesuffix("/")
                if repository:
                    _, _, raw_path = raw_path.partition("/")
                    if not raw_path or not raw_path.startswith(prefix):
                        continue
                    raw_path = raw_path[len(prefix):]
                    if not raw_path:
                        continue
                path = safe_path(raw_path)
                mode = stat.S_IFMT(entry.external_attr >> 16)
                need(mode in (0, stat.S_IFDIR, stat.S_IFREG) and not entry.flag_bits & 1,
                     "请移除链接、特殊文件或 ZIP 密码后再导入。")
                if entry.is_dir() or skip(path):
                    continue
                if not entry.flag_bits & 0x800 and not path.isascii():
                    try:
                        path = safe_path(path.encode("cp437").decode("gb18030"))
                    except UnicodeError:
                        pass
                total += entry.file_size
                need(total <= MAX_UNPACKED and len(files) < MAX_FILES, "解压后最多 40 MB、600 个文件。")
                with archive.open(entry) as stream:
                    data = stream.read(entry.file_size + 1)
                need(len(data) == entry.file_size, "压缩包数据不完整。")
                files.append((path, data))
    except (ValueError, OSError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error):
        raise Rule("无法解压，请使用完整、未加密的标准 ZIP 文件。") from None
    return files


def collect(files: list[tuple[str, bytes]]) -> dict[str, bytes]:
    need(0 < len(files) <= MAX_FILES and sum(len(v) for _, v in files) <= MAX_UPLOAD,
         "请选择 20 MB 以内的技能包，最多 600 个文件。")
    if len(files) == 1 and files[0][0].lower().endswith(".zip"):
        files = unpack_zip(files[0][1])
    index = {}
    seen = set()
    for raw, data in files:
        path = safe_path(raw)
        if skip(path):
            continue
        need(path.casefold() not in seen, "技能包中存在重复路径，请先重命名。")
        seen.add(path.casefold())
        index[path] = data
    need(any(k.lower().endswith(".md") for k in index), "技能包中找不到 Markdown 文件。请添加 SKILL.md 或其他 .md 文件。")
    return index


def decode(data: bytes) -> str:
    for charset in ("utf-8-sig", "gb18030"):
        try:
            text = data.decode(charset)
            if "\x00" not in text:
                return text.replace("\r\n", "\n").strip()
        except UnicodeError:
            continue
    raise Rule("请使用 UTF-8 或 GB18030 编码的文本文件。")


def frontmatter(body: str) -> tuple[dict, str]:
    parts = re.split(r"^---[ \t]*$", body, maxsplit=2, flags=re.M)
    if len(parts) < 3 or parts[0].strip():
        return {}, body
    head = txt(parts[1], "技能头", 16000, False)
    try:
        for event in yaml.parse(head, Loader=yaml.SafeLoader):
            need(not getattr(event, "anchor", None) and not getattr(event, "tag", None),
                 "技能头不支持引用或自定义标签。")
        values = yaml.safe_load(head) or {}
    except (yaml.YAMLError, ValueError, RecursionError):
        raise Rule("技能头格式不正确，请检查 name 和 description。") from None
    need(isinstance(values, dict), "技能头应使用键值格式。")
    # Metadata is descriptive only. A package cannot assign tools, roles or MCP endpoints.
    return values, parts[2].strip()


def describe(path: str, content: bytes) -> dict:
    meta, text = frontmatter(decode(content))
    body = txt(text, "技能内容", MAX_BODY)
    heading = re.search(r"^#\s+([^\n]+)", body, flags=re.M)
    file = PurePosixPath(path)
    fallback = (file.parent.name if file.name.lower() in ("skill.md", "readme.md") else "") or file.stem
    name = meta.get("name") or (heading and heading.group(1)) or fallback
    description = meta.get("description") or next((l for l in body.splitlines() if l and not l.startswith("#")), "")
    title = re.sub(r"[/\\\s]+", " ", str(name)).strip()[:50]
    item = dict(name=title or "导入的技能", description=" ".join(str(description).split())[:240],
                content=body, entry=path)
    if meta.get("channel") in ("agent1688", "chat"):
        item["channel"] = meta["channel"]
    return item


def seal(actor: str, files: dict[str, bytes]) -> str:
    if not files:
        return ""
    values = {k: base64.b64encode(v).decode("ascii") for k, v in files.items()}
    packed = zlib.compress(config.serialize(values).encode("utf8"))
    token = config.encrypt(config.serialize(["personal-skill-v1", actor, base64.b64encode(packed).decode("ascii")]))
    need(len(token) <= MAX_TICKET, "附带资源过大，请精简示例或图片后再导入。")
    return token


def resources(actor: str, token: str) -> dict[str, bytes]:
    if not token:
        return {}
    need(isinstance(token, str) and len(token) <= MAX_TICKET, "技能包无效，请重新选择文件。")
    try:
        tag, owner, raw = json.loads(config.decrypt(token))
    except (InvalidToken, ValueError, TypeError, UnicodeError):
        raise Rule("技能包校验失败，请重新选择文件。") from None
    need(tag == "personal-skill-v1" and owner == actor, "此技能包属于其他成员。", 403, "FORBIDDEN")
    values = json.loads(zlib.decompress(base64.b64decode(raw)))
    return {k: base64.b64decode(v) for k, v in values.items()}


def entries(index: dict[str, bytes]) -> list[str]:
    markdown = sorted((k for k in index if k.lower().endswith(".md")),
                      key=lambda k: (k.count("/"), PurePosixPath(k).name.lower() != "readme.md", k.casefold()))
    skills = [k for k in markdown if PurePosixPath(k).name.lower() == "skill.md"]
    return skills or markdown[:1]


def package(index: dict[str, bytes], path: str, actor: str) -> dict:
    main = describe(path, index[path])
    prefix = path[:-len(PurePosixPath(path).name)]
    # Keep siblings of the selected skill. Never mix files belonging to another package.
    nested = [k[:-len("SKILL.md")] for k in entries(index) if k != path and k.startswith(prefix)]
    files = {k[len(prefix):]: data for k, data in index.items()
             if k.startswith(prefix) and k != path and not any(k.startswith(skip_dir) for skip_dir in nested)}
    return {**main, "resources": sorted(files), "package": seal(actor, files)}


def preview(files: list[tuple[str, bytes]], actor: str, entry: str = "") -> dict:
    index = collect(files)
    candidates = entries(index)
    need(not entry or entry in candidates, "请从该技能包中选择技能。")
    return {"entries": candidates, "skill": package(index, entry or candidates[0], actor)}


def read_uploads(uploads, actor, entry=""):
    files = []
    remaining = MAX_UPLOAD
    for upload in uploads:
        data = upload.file.read(remaining + 1)
        remaining -= len(data)
        need(remaining >= 0, "导入文件合计不能超过 20 MB。")
        files.append((upload.filename or "", data))
    return preview(files, actor, entry)


def read_all_uploads(uploads, actor) -> list[dict]:
    files = []
    remaining = MAX_UPLOAD
    for upload in uploads:
        data = upload.file.read(remaining + 1)
        remaining -= len(data)
        need(remaining >= 0, "导入文件合计不能超过 20 MB。")
        files.append((upload.filename or "", data))
    index = collect(files)
    return [package(index, path, actor) for path in entries(index)]


def fetch_url(url: str, actor: str, entry: str = "") -> dict:
    """Download a public HTTPS .md, .zip, or GitHub repository URL and preview its skills."""
    import httpx
    from urllib.parse import urlsplit
    raw_url = (url or "").strip()
    parsed = urlsplit(raw_url)
    need(parsed.scheme == "https" and bool(parsed.hostname), "请提供有效的 HTTPS 地址。")
    host = parsed.hostname.casefold()
    need(host not in ("localhost", "127.0.0.1", "0.0.0.0") and not host.endswith(".local"),
         "不支持内网地址。")
    targets = [raw_url]
    gh = re.fullmatch(r"/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?", parsed.path)
    if host == "github.com" and gh:
        owner, repo = gh.group(1), gh.group(2)
        targets = [
            f"https://github.com/{owner}/{repo}/archive/refs/heads/main.zip",
            f"https://github.com/{owner}/{repo}/archive/refs/heads/master.zip",
        ]
    last_err = "无法拉取该地址的技能包。"
    with httpx.Client(follow_redirects=True, timeout=25) as client:
        for target in targets:
            try:
                with client.stream("GET", target, headers={"User-Agent": "Junru-Skill-Importer/1.0"}) as resp:
                    if resp.status_code == 404 and len(targets) > 1:
                        continue
                    need(200 <= resp.status_code < 300, f"远程地址返回状态 {resp.status_code}。")
                    buf = bytearray()
                    for chunk in resp.iter_bytes(65536):
                        buf.extend(chunk)
                        need(len(buf) <= MAX_UPLOAD, "远程技能包不能超过 20 MB。")
                    filename = PurePosixPath(urlsplit(str(resp.url)).path).name or "skill.md"
                    ctype = (resp.headers.get("content-type") or "").casefold()
                    if "zip" in ctype or bytes(buf[:2]) == b"PK":
                        if not filename.lower().endswith(".zip"):
                            filename = "skill.zip"
                    elif not filename.lower().endswith((".md", ".markdown", ".txt", ".zip")):
                        filename = "SKILL.md"
                    return preview([(filename, bytes(buf))], actor, entry)
            except Rule:
                raise
            except Exception as exc:
                last_err = f"拉取失败：{type(exc).__name__}"
    raise Rule(last_err)


def export_zip(data, files):
    """Regenerate the current edited entry, preserving the resource paths and binary bytes."""
    header = {k: data[k] for k in ("name", "description", "channel", "auto") if k in data}
    front = yaml.safe_dump(header, allow_unicode=True, sort_keys=False, width=240)
    raw = ("---\n" + front + "---\n\n" + data["content"] + "\n").encode("utf8")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("SKILL.md", raw)
        for path, value in sorted(files.items()):
            package.writestr(safe_path(path), value)
    return output.getvalue()
