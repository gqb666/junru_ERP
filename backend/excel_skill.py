"""Spreadsheet method shared by authorized chats. No vendor CLI or external endpoint is exposed."""
from functools import lru_cache
import re

from . import config,skills
from .core import need

ID="xlsx"
KEY="guide:"+ID
TITLE="Excel 工作簿"
SCOPE={"files","query","library","playbooks"}
REQUEST=re.compile(r"(?<![a-z])(?:excel|xlsx?)(?![a-z])|工作簿|制表|导出.{0,8}(?:表|清单)|"
                   r"(?:做成?|转为|转成|制作|生成|整理成|复刻|还原).{0,6}(?:表格?|清单)|表格.{0,6}导出|表头|按图.{0,6}表|"
                   r"列宽|行高|分表|工作表|合并单元格|每.{1,5}一张表|一店一表|样表|\bsheet\b",re.I)


@lru_cache(maxsize=1)
def method():
    # The deployment contains our SKILL.md adapter. The original package and
    # its reviewed checker remain in the private, independently synced library.
    path=config.ROOT/"skills"/"excel-workbook"/"SKILL.md"
    return skills.read_markdown(path.read_text(encoding="utf8"))


def card(installed):
    data=method()
    body=data["content"].strip()
    return dict(id=ID,title=TITLE,category="分析报表",summary="用文字描述用途即可制表，也可参考样图、计算公式或核对已有工作簿。",mode="mapped",
                tools=["create_workbook","draw_chart"],guide=body,manual=body,references=[],
                version=(installed or {}).get("version","builtin"),scripts=bool((installed or {}).get("scripts")),
                shortened=False)


def selected(flags):
    need(SCOPE<=flags,"使用 Excel 工作簿需开启技能库、扩展技能、聊天内查数和个人文件。",403,"FORBIDDEN")
    body=method()["content"].strip()
    return dict(id=KEY,name=TITLE,content=body,version=config.hash_body(body),
                tools=["create_workbook","draw_chart"],builtin=False,status="已发布")


def supplied(skill,profile):
    """A selected or bound copy can replace the default instructions, without changing grants."""
    for item in (skill,*(profile or {}).get("skills",())):
        body=(item or {}).get("content","")
        if "create_workbook" in body and "worksheets" in body:return True
    return False


def auto(text,template,flags,allowed,skill=None,profile=None):
    """Choose extra guidance only. Tool access and supported layouts depend on grants."""
    return bool(SCOPE<=flags and "create_workbook" in allowed and
                (template or REQUEST.search(text) or supplied(skill,profile)))
