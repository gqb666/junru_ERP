"""Shared file envelope checks, before any parser or file storage."""
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED, BadZipFile
import re

from .core import Rule, need

_LIMIT=32*1024**2
_BLOCKED="请移除宏、嵌入对象和外部链接后再上传"
_PLAIN="文件内容与扩展名不符，请选择原始文本文件"
_EXT=re.compile(r"(?:^|/)(?:externallinks|macrosheets|intlmacrosheets|embeddings|activex|querytables)/|vbaproject|(?:^|/)connections\.xml$")
_PRINTER_SETTINGS=re.compile(r"(?:ppt|xl|word)/printersettings/printersettings\d+\.bin$")


def plain(data):
    need(not data.startswith((b"PK\x03\x04",b"%PDF-",b"\xd0\xcf\x11\xe0",b"\x89PNG",b"\xff\xd8\xff",b"MZ\x90",b"\x7fELF"))
         and not re.search(rb"[\x00-\x08\x0b\x0e-\x1f]",data),_PLAIN)
    try:return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:return data.decode("gb18030")
        except UnicodeDecodeError:raise Rule(_PLAIN) from None


def pdf(data):
    need(data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:],"请上传完整的 PDF 文件")
    need(not re.search(rb"/(?:JavaScript|JS|Launch|EmbeddedFile|RichMedia)\b",data),"请先移除 PDF 中的脚本和嵌入文件")


def spreadsheet(data,max_parts=500):
    office_package(data, "xlsx", max_parts)


def office_package(data, kind, max_parts=600):
    """Validate a bounded OOXML package, including a chart's embedded workbook."""
    main_path, family = {
        "xlsx": ("xl/workbook.xml", "spreadsheetml.sheet"),
        "docx": ("word/document.xml", "wordprocessingml.document"),
        "pptx": ("ppt/presentation.xml", "presentationml.presentation"),
    }[kind]
    base, filename = main_path.split("/")
    need(data.startswith(b"PK\x03\x04"),"请上传完整的 " + kind.upper() + " 文件")
    try:
        with ZipFile(BytesIO(data)) as z:
            parts=z.infolist()
            need(len(parts)<=max_parts and sum(i.file_size for i in parts)<=_LIMIT,"Office 文件展开后过大，请拆分后导入")
            names=set()
            main=False
            for part in parts:
                key=part.filename.casefold()
                need(not (part.flag_bits&1) and part.compress_type in (ZIP_STORED,ZIP_DEFLATED)
                     and key not in names and not key.startswith("/") and "\\" not in key and ".." not in key.split("/")
                     and part.orig_filename==part.filename,"Office 文件包含重复、加密或无效文件")
                names.add(key)
                if kind == "pptx" and key == "ppt/embeddings/" and part.is_dir():
                    continue
                if kind == "pptx" and re.fullmatch(r"ppt/embeddings/[^/]+\.xlsx", key):
                    spreadsheet(z.read(part))
                    continue
                if _PRINTER_SETTINGS.fullmatch(key):
                    continue
                need(not (_EXT.search(key) or key.endswith((".bin",".vba",".exe",".dll"))),
                     f"{_BLOCKED}（{part.filename}）")
                if not key.endswith((".xml",".rels")):continue
                blob=z.read(part)
                # OOXML documents may use UTF-16. No DTD or custom XML entities are needed.
                need(not re.search(rb"<!\s*(?:doctype|entity)",blob.replace(b"\x00",b""),re.I),
                     f"{_BLOCKED}（{part.filename}）")
                if key.endswith(".rels") or key=="[content_types].xml":
                    for node in ElementTree.fromstring(blob):
                        attr={k.casefold():v.casefold().strip() for k,v in node.attrib.items()}
                        link_type=attr.get("contenttype","")+attr.get("type","")
                        target=attr.get("target","")
                        need(attr.get("targetmode")!="external" and not re.match(r"^(?:[a-z][a-z0-9+.-]*:|//|\\)",target)
                             and not any(w in link_type for w in ("macroenabled","vbaproject","macrosheet","externallink","oleobject","activex")),
                             f"{_BLOCKED}（{part.filename}）")
                        if (key=="[content_types].xml" and attr.get("partname")=="/"+main_path
                            and link_type==f"application/vnd.openxmlformats-officedocument.{family}.main+xml"):
                            main=True
            required = {main_path, "_rels/.rels"}
            if kind != "docx":
                required.add(f"{base}/_rels/{filename}.rels")
            need(main and required <= names, "请另存为标准 " + kind.upper() + " 文件")
    except (BadZipFile,ElementTree.ParseError,RuntimeError,ValueError,OSError,NotImplementedError):
        raise Rule("无法读取 Office 文件，请检查格式和文件完整性") from None
