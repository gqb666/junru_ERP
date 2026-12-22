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
    """Only a bounded, unencrypted, self-contained OOXML document is accepted."""
    need(data.startswith(b"PK\x03\x04"),"文件内容不是 XLSX 工作簿")
    try:
        with ZipFile(BytesIO(data)) as z:
            parts=z.infolist()
            need(len(parts)<=max_parts and sum(i.file_size for i in parts)<=_LIMIT,"工作簿过大，请分表导入")
            names=set()
            main=False
            for part in parts:
                key=part.filename.casefold()
                need(not (part.flag_bits&1) and part.compress_type in (ZIP_STORED,ZIP_DEFLATED)
                     and key not in names and not key.startswith("/") and "\\" not in key and ".." not in key.split("/")
                     and part.orig_filename==part.filename,"工作簿包含重复、加密或无效文件")
                names.add(key)
                need(not (_EXT.search(key) or key.endswith((".bin",".vba",".exe",".dll"))),_BLOCKED)
                if not key.endswith((".xml",".rels")):continue
                blob=z.read(part)
                # OOXML documents may use UTF-16. No DTD or custom XML entities are needed.
                need(not re.search(rb"<!\s*(?:doctype|entity)",blob.replace(b"\x00",b""),re.I),_BLOCKED)
                if key.endswith(".rels") or key=="[content_types].xml":
                    for node in ElementTree.fromstring(blob):
                        attr={k.casefold():v.casefold().strip() for k,v in node.attrib.items()}
                        kind=attr.get("contenttype","")+attr.get("type","")
                        target=attr.get("target","")
                        need(attr.get("targetmode")!="external" and not re.match(r"^(?:[a-z][a-z0-9+.-]*:|//|\\)",target)
                             and not any(w in kind for w in ("macroenabled","vbaproject","macrosheet","externallink","oleobject","activex")),_BLOCKED)
                        if (key=="[content_types].xml" and attr.get("partname")=="/xl/workbook.xml"
                            and kind=="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"):
                            main=True
            need(main and {"xl/workbook.xml","_rels/.rels","xl/_rels/workbook.xml.rels"}<=names,"请另存为标准 XLSX 工作簿")
    except (BadZipFile,ElementTree.ParseError,RuntimeError,ValueError,OSError,NotImplementedError):
        raise Rule("无法读取工作簿，请检查格式和文件完整性") from None
