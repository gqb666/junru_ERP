"""Office skills use typed, private rendering jobs, with no executable model input."""
import base64
import json
import subprocess
import tempfile

from cloud import office_job
from . import ai_access, artifacts, cloud, db, office_files
from .core import Rule, need

SKILLS = {"minimax-xlsx": "create_workbook", "pptx-generator": "create_presentation",
          "minimax-docx": "create_document"}
FORMATS = {"create_presentation": "pptx", "create_document": "docx"}
LABELS = {"create_presentation": "制作 PPT", "create_document": "制作 Word"}
RIGHTS = {"query", "library", "files"}


def obj(props, required=()):
    return dict(type="object", properties=props, required=list(required), additionalProperties=False)


def array(spec, maximum):
    return dict(type="array", items=spec, minItems=1, maxItems=maximum)


def string(size):
    return dict(type="string", minLength=1, maxLength=size)


def table(limit, columns):
    return obj(dict(columns=array(string(100), columns),
                    rows=array(array({"type":["string","number","null"],"maxLength":800}, columns), limit)),
               ["columns","rows"])


CHART = obj(dict(
    kind=dict(type="string",enum=["bar","column","line","pie"]),
    categories=array(string(32),20),
    series=array(obj(dict(name=string(60), values=array({"type":"number"},20)), ["name","values"]),6)
),["kind","categories","series"])
PRESENTATION = dict(
    title=string(90),layout=dict(type="string",maxLength=24),
    body=string(238),points=array(string(120),8),table=table(30,12),chart=CHART,notes=string(2600),
    subtitle=string(240),speaker_notes=string(2600),source=string(120))
# Models often include harmless presentation metadata such as subtitle or
# speaker_notes. Keep the typed fields above while allowing the renderer to
# ignore future layout hints instead of rejecting the entire deck.
PRESENTATION["additionalProperties"] = True
DOCUMENT = dict(heading=string(160),level={"type":"integer","enum":[1,2]},
                paragraphs=array(string(5000),60),bullets=array(string(1000),48),
                table=table(300,12),page_break={"type":"boolean"})


def menu(user, flags):
    from . import skill_hub, skill_catalog
    if not RIGHTS <= flags or not ai_access.permitted(user, "create_workbook"):
        return []
    disabled = skill_hub.disabled_for(user)
    rows = []
    for key in SKILLS:
        path = skill_hub.ROOT / "local" / key / "SKILL.md"
        if key in disabled or not path.is_file():
            continue
        info = path.stat()
        name, description, _ = skill_catalog.metadata(path, info.st_mtime_ns, info.st_size)
        rows.append(dict(id="hub:" + key, name=name, description=description))
    return rows


def enabled(user, flags):
    return {SKILLS[item["id"][4:]] for item in menu(user, flags)}


def configure(turn, user, flags, tool):
    if "create_workbook" not in turn.allowed:
        return
    common = dict(title=string(100), theme=dict(type="string",enum=["ocean","forest","clay"]))
    for name in sorted(enabled(user, flags)):
        if name == "create_presentation":
            entry = tool(name, "用 pptx-generator 制作可编辑 PPTX。slides 包括封面。每页用短标题，"
                         "body 最多 238 个字符只写结论，points、table、chart 三选一，长说明放 notes。"
                         "若正文超长先拆成两页，不要改用 run_python 或脚本代替 PPT。图表用数字序列。",
                         dict(**common, slides=array(obj(PRESENTATION,["title"]),60)), ["title","slides"])
        elif name == "create_document":
            entry = tool(name, "用 minimax-docx 制作 Word DOCX。按章节提供标题、正文段落、要点或原生表格。"
                         "每节至少有一项正文内容。标题用 heading，正文 paragraphs 为字符串数组。",
                         dict(**common, subtitle=string(240), sections=array(obj(DOCUMENT),80)), ["title","sections"])
        else:
            continue
        turn.task.capabilities[name] = entry
        turn.allowed.add(name)


def check_rows(item, label):
    t = item.get("table")
    if t:
        need(all(len(row) == len(t["columns"]) for row in t["rows"]),
             label+"的表格每行必须与表头等宽。",422,"TASK_INPUT")
    chart = item.get("chart")
    if chart:
        need(all(len(s["values"])==len(chart["categories"]) for s in chart["series"]),
             label+"的系列与类别数量不一致。",422,"TASK_INPUT")
        if chart["kind"]=="pie":
            values=chart["series"][0]["values"]
            need(len(chart["series"])==1 and min(values)>=0 and sum(values)>0,
                 label+"的饼图需要一组非负数据且合计大于零。",422,"TASK_INPUT")


def validate(name, args):
    items = args.get("sections") if name=="create_document" else args.get("slides")
    for n, item in enumerate(items, 1):
        if name=="create_document":
            label = f"第 {n} 节"
            need(item.get("paragraphs") or item.get("bullets") or item.get("table"),
                 label+"缺少段落、列表或表格。",422,"TASK_INPUT")
        else:
            label = f"第 {n} 页"
            objects = set(item) & {"points","table","chart"}
            cover = item.get("layout") in {"cover","section"}
            need(len(objects)<=1 and not (objects and cover), label+"请保留一种主体内容，封面与章节页仅用标题和副标题。",422,"TASK_INPUT")
            need(cover or item.get("body") or objects, label+"缺少正文或图表。",422,"TASK_INPUT")
            need(len(item.get("body",""))<=(90 if cover or objects else 238),
                 label+"正文过长，请精简或拆页。",422,"TASK_INPUT")
        check_rows(item,label)
    try:
        size = len(json.dumps(args,ensure_ascii=False,allow_nan=False).encode())
    except ValueError:
        raise Rule("请检查数字和文字格式。",422,"TASK_INPUT") from None
    need(size<=500000,"请将长文档拆分成多个文件。",422,"TASK_INPUT")


def generate(data):
    if cloud.mode()=="server":
        result=cloud.request(dict(action="approved",entry="office",document=data))
        need(result.get("engine")=="office" and result.get("entry")=="office" and result.get("network") is False,
             "未收到有效的离线文档回执。",502,"JOB_FAILED")
        return base64.b64decode(result["body"],validate=True)
    with tempfile.TemporaryDirectory(prefix="junru-office-") as folder:
        return office_job.render(data,folder,local=True)


def run(turn,name,args):
    from .task_journal import transaction
    validate(name,args)
    kind=FORMATS[name]
    title=args["title"].strip()
    if title.lower().endswith("."+kind):
        title=title[:-5].strip()
    filename=artifacts.filename(title+"."+kind)

    def actor(session):
        user=turn.verify(session)
        need(name in turn.allowed and name in enabled(user,ai_access.flags(user)),
             "办公技能已停用或授权已变更。",403,"FORBIDDEN")
        return user

    with db.Session() as s:
        actor(s)
    try:
        blob=generate({**args,"title":title,"kind":kind})
        pages=office_files.contents(blob,kind,generated=True)
        if kind=="pptx":
            need(len(pages)==len(args["slides"]), "幻灯片页数与要求不符。",422,"OUTPUT_INVALID")
    except (OSError,ValueError,subprocess.TimeoutExpired):
        raise Rule("文档未生成，请检查内容长度、表格密度和生成组件。",422,"JOB_FAILED") from None
    with transaction() as s:
        user=actor(s)
        meta=artifacts.save(user,filename,blob,"program",directory=turn.directory_id)
    turn.evidence.sources.append(dict(title=filename,file_id=meta["id"],file_kind=kind,tool=name,month=turn.month))
    summary=f"已生成 {len(pages)} 页幻灯片" if kind=="pptx" else f"已生成 {len(args['sections'])} 节 Word 文档"
    return dict(name=filename,kind=kind,summary=summary,size=meta["size"])
