"""Read only the document body and slides. Never follow external relationships."""
from io import BytesIO
import posixpath
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile

from .core import need, Rule
from .upload_validation import office_package

MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _paragraphs(root, ns):
    return "\n".join(
        "".join(n.text or "" for n in para.iter(ns+"t"))
        for para in root.iter(ns+"p")
    ).strip()


def _slides(archive):
    deck = ET.fromstring(archive.read("ppt/presentation.xml"))
    ids = deck.findall(f"{P}sldIdLst/{P}sldId")
    rels = ET.fromstring(archive.read("ppt/_rels/presentation.xml.rels"))
    links = {r.get("Id"): r.get("Target") for r in rels if r.get("Type", "").endswith("/slide")}
    names = [posixpath.normpath(posixpath.join("ppt", links[item.attrib[REL]])).lstrip("/") for item in ids]
    need(0 < len(names) <= 300 and len(set(names)) == len(names), "请检查幻灯片清单。")
    pages = []
    for i, name in enumerate(names, 1):
        need(name.startswith("ppt/slides/") and name.endswith(".xml"), "幻灯片引用无效。")
        slide = ET.fromstring(archive.read(name))
        need(slide.tag == P+"sld", f"第 {i} 页无法读取。")
        pages.append(_paragraphs(slide, A))
    return pages


def contents(data, kind, *, generated=False):
    office_package(data, kind)
    try:
        with ZipFile(BytesIO(data)) as package:
            if kind == "docx":
                body = ET.fromstring(package.read("word/document.xml")).find(W+"body")
                need(body is not None, "Word 文档缺少正文。")
                pages = [_paragraphs(body, W)]
            else:
                pages = _slides(package)
            if generated:
                need(not package.testzip(), "文件解压校验失败。")
                need(all(pages), "生成的文档或幻灯片有空白内容。")
            return pages
    except (KeyError, TypeError, ValueError, ET.ParseError, BadZipFile, OSError):
        raise Rule("文件内容不完整，请核对格式。", 422, "INVALID_OFFICE") from None


def extract(data, kind):
    pages = contents(data, kind)
    text = pages[0] if kind == "docx" else "\n\n".join(
        f"[第 {i} 页]\n{page}" for i, page in enumerate(pages, 1)
    )
    return text[:250000] + ("\n（预览已截断）" if len(text) > 250000 else "")
