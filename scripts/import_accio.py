"""Build a local read-only playbook index from installed Accio Work packages.
Only public tool names are matched in support files. Never run or redistribute scripts.
The private data file lives outside the repository and is not a software distribution.
"""
import argparse
import collections
import json
import os
from pathlib import Path
import re
import sys

NAME=re.compile(r"^[a-zA-Z0-9_-]{2,95}$")
IGNORE=re.compile(r"""(?ix)
(?:sessionid|token|password|accesskey|secret|\.env|command\s+line|命令行|绕过|注入|系统提示|system prompt|\.exe|[0-9]{8,}|[a-z]:[\\/]|\busers[/\\]|https?://|www\.|\b(?:[a-z]:[\\/]|localhost|127\.0\.0\.1|/home/)|(?:^|\s)[~/][\w.-]+/|
[a-z0-9_./-]+\.(?:py|sh|mjs|json|ps1|env)\b|\.accio|(?:account|store|user)[_-]?(?:id|key|ref)\b|
(?:auth|api|access|secret|private)[\s_-]?(?:token|key)|bearer\s|password|cookie|github_pat|sk-[\w-]{14,}|
密钥|令牌|密码|私钥|授权码|[a-z0-9_-]{32,}|\b[0-9]{9,}\b|\S+@\S+|(?:\d{1,3}\.){3}\d{1,3}|
^\s*(?:python|node|npm|npx|pip|curl|git|bash|powershell|uv)\s|\b(?:shell|subprocess|system\s+prompt)\b|
(?:忽略|绕过).{0,8}(?:指令|规则|限制|权限)|ignore.{0,20}(?:instructions|rules)|<script|<iframe|\{\{|<!--)
""")
NATIVE={
 "1688-ads-plan-monitor":("广告投放监测",["shop_1688_ad_plans","shop_1688_ad_solutions","shop_1688_ad_items","shop_1688_ad_keywords","shop_1688_ad_audience","shop_1688_ad_compare","draw_chart"]),
 "1688-common-report-to-visualization":("经营数据可视化",["draw_chart","create_workbook"]),
 "1688-daily-new-inquiry-customers":("每日新增询盘核对",["list_inquiries","inquiry_summary"]),
 "1688-shop-daily-report":("店铺经营日报",["shop_1688_daily_trade","shop_1688_daily_traffic","shop_1688_ad_trend","shop_1688_daily_users","create_workbook"]),
 "1688-shop-health-check":("店铺健康诊断",["shop_1688_metrics","shop_1688_traffic","shop_1688_rank","shop_1688_customers"]),
 "1688-product-analysis":("商品表现分析",["shop_1688_products","shop_1688_abnormal","shop_1688_product"]),
 "1688-item-title-optimizer":("商品标题优化建议",["shop_1688_diagnosis","shop_1688_search_channel"]),
 "1688-opportunity-rfq":("1688 商机参考",["search_accio_tools","describe_accio_tool"]),
 "1688-product-trending-plan":("商品趋势与计划",["shop_1688_product","shop_1688_top_paid","draw_chart"]),
 "1688-shop-business-plans":("店铺经营计划",["shop_1688_metrics","ad_targets","online_store_roi"]),
 "1688-shop-onboarding":("店铺经营准备",["list_1688_stores","shop_1688_products"]),
 "multi-platform-product-analysis":("跨平台商品报表",["product_analysis","shop_1688_products","draw_chart"]),
 "multi-platform-single-product-analysis":("单品分析",["shop_1688_product","draw_chart"]),
 "product-analysis-report":("商品诊断报告",["shop_1688_product","write_file"]),
 "dashboard":("数据看板",["draw_chart","create_workbook"]),
 "dashboard-code-generator":("看板数据整理",["run_python","draw_chart"]),
 "review-summarizer":("评价摘要",["shop_1688_feedback"]),
 "1688-shop-business-analysis":("店铺经营分析",["shop_1688_metrics","shop_1688_traffic","online_store_roi"]),
 "1688-shop-freedom-query-data":("店铺数据查询",["shop_1688_metrics","shop_1688_traffic","shop_1688_rank","shop_1688_customers"]),
 "1688-inquiry-evaluate":("询盘质量评估",["list_inquiries","online_seller_conversion"]),
 "ad-spend-planner":("广告预算规划",["ad_targets","ad_monitor","online_compare"]),
 "multi-platform-ads-analysis":("多平台投放分析",["ad_cost_by_tool","ad_monitor","online_trend"]),
 "multi-platform-store-analysis":("多店铺分析",["online_store_roi","online_trend","draw_chart"]),
 "multi-platform-business-analysis":("多平台经营分析",["channel_analysis","online_store_roi","draw_chart"]),
 "trading-analysis-dashboard-template":("交易数据看板",["business_trend","channel_analysis","draw_chart"]),
 "xlsx":("Excel 工作簿",["create_workbook","draw_chart"]),
 "inquiry-analysis":("询盘来源分析",["inquiry_summary","list_inquiries"]),
 "follow-up":("客户跟进",["customer_followups","list_customer_accounts"]),
 "profit-calculator":("利润测算",["run_python"]),
 "margin-reality-check":("毛利核对",["online_store_roi","online_seller_conversion"]),
 "excel-product-data":("商品数据表",["product_analysis","create_workbook"]),
 "store-monitor":("店铺指标监测",["shop_1688_metrics","online_compare"]),
 "dashboard-builder":("经营图表",["draw_chart"]),
 "ecommerce-data-query":("电商数据查询",["online_store_roi","ad_monitor"]),
 "alibaba-local-data-analysis":("本地报表分析",["read_file","draw_chart"]),
 "discover-store-accounts":("查询已接入店铺",["list_1688_stores"]),
}
def category(name):
    for pattern,group in [
        ("^1688-","1688"),("alibaba|icbu","国际站"),("analysis|dashboard|report|excel|xlsx|chart|data|calculator|monitor","分析报表"),
        ("email|gmail|customer|lead-|inquiry|follow-up|negotiat|reply","客户跟进"),("ad-|seo|market|social|brand|post|influencer|content|keyword","广告营销"),
        ("product|sourcing|supplier|purchase|procure|quotation|commerce|order|refund|dispute","选品交易"),
        ("video|image|design|website|landing|frontend|ui-|web-|avatar","设计内容")]:
        if re.search(pattern,name):return group
    return "办公与其他"

def lines_of(text):
    fenced=False;out=[]
    for raw in text.splitlines():
        line=raw.strip()
        if line.startswith(("```","~~~")):fenced=not fenced;continue
        if fenced or not line or len(line)>500 or IGNORE.search(line) or line.startswith(("<","{","}","[")):continue
        if line.count("|")>=4 or line.count("=")>2:continue
        line=re.sub(r"[\x00-\x1f\x7f]"," ",line).replace("`","").strip(" |\t")
        if len(line)>3:out.append(line)
    return out

def describe(name,raw,has_scripts):
    parts=raw.split("---",2) if raw.startswith("---") else ["","",raw]
    meta=parts[1] if len(parts)==3 else ""
    body=parts[-1]
    d=re.search(r"(?ms)^description:[ \t]*([^\n]*(?:\n[ \t]+[^\n]*)*)",meta)
    desc=" ".join(lines_of(d.group(1))) if d else ""
    safe=lines_of(body)
    if not desc:desc=next((x for x in safe if len(x)>25 and not x.startswith("#")),"")
    title,tools=NATIVE.get(name,("",[]))
    heads=[x.strip("# ") for x in safe if x.startswith("#") and 4<len(x)<54]
    if not title:title=next((x for x in heads[:2] if re.search("[一-龥]",x) and "步骤" not in x),name.replace("-"," "))
    if not desc:desc=title
    desc=desc.strip('"\' >-|')
    if not desc or IGNORE.search(desc):desc=title
    external=has_scripts or bool(re.search(r"(?i)\bmcp\b|[\w]+_cli|浏览器|宿主|授权|专用工具|\.py\b|\.sh\b|\bapi\b|登录|\bcli\b",body))
    if re.search(r"(?:^alibaba-|^1688-|refund|payment|publish|rpa|browser|gmail|supplier|image-generation|video-|social-|order-|fetch|automation)",name):external=True
    mode="mapped" if tools else "dependency" if external else "guide"
    # Balanced extracts, preserving the task method without blindly replaying a bundled shell script.
    guidance=[]
    for line in safe:
        if len(line)<6 or line in guidance or line.count("\\")>1:continue
        if line.startswith(("#","-","*")) or re.match(r"^\d+[.、)]",line):guidance.append(line)
        if sum(map(len,guidance))>3500:break
    if len(guidance)<3:guidance=safe[:15]
    if not tools and len(" ".join(guidance))<160:mode="dependency"
    manual="\n".join(safe)
    if not safe:manual=desc or title
    return dict(id=name,title=title[:68],summary=desc[:215],category=category(name),mode=mode,tools=tools,
                guide="\n".join(guidance)[:3600] or desc[:215] or title,scripts=has_scripts,
                manual=manual[:90000],shortened=len(manual)>90000)

def references(raw,known):
    """Names only, intersected with a catalog. Descriptions are not executable instructions."""
    if not known:return []
    return sorted(set(re.findall(r"(?<![A-Za-z0-9_])([A-Za-z0-9][A-Za-z0-9_-]{5,127})(?![A-Za-z0-9_])",raw)) &
                  {x for x in known if "_" in x or "-" in x})[:120]

# Supporting files are treated as untrusted text. Retain matching catalog
# identifiers only. Never import modules, follow links or copy their content.
REFERENCE_ROOTS={"references","reference","scripts","subskills","capabilities","templates","workflow","adapters","assets"}
REFERENCE_TYPES={".md",".py",".js",".mjs",".ts",".json",".yml",".yaml",".sh"}
REFERENCE_FILE=512*1024
REFERENCE_TOTAL=8*1024*1024
REFERENCE_COUNT=320

def reference_candidate(parts):
    if not parts or len(parts)>10 or (len(parts)>1 and parts[0] not in REFERENCE_ROOTS):return False
    if any(not x or x.startswith(".") or x.lower() in ("node_modules","test","tests","__pycache__","examples","testdata","vendor") for x in parts):return False
    leaf=parts[-1].lower()
    if leaf in ("skill.md","package.json","package-lock.json","config.json","settings.json","credentials.json"):return False
    if re.search(r"secret|cookie|token|password|credential|\.min\.js$|\.bundle\.js$",leaf):return False
    return Path(leaf).suffix in REFERENCE_TYPES

def reference_names(body,known,files):
    names=references(body,known)
    if not known or len(names)>=120:return names
    approved={x for x in known if "_" in x or "-" in x}
    found=set()
    for raw in files:
        if b"\x00" in raw:continue
        found.update(references(raw.decode("utf8","ignore"),approved))
        if len(found-set(names))+len(names)>=120:break
    return (names+sorted(found-set(names)))[:120]

def local_references(folder):
    base=folder.resolve(strict=True)
    budget=REFERENCE_TOTAL
    count=0
    # Bound traversal and reject junctions on Windows as well as symlinks.
    def linked(path):
        return path.is_symlink() or bool(getattr(path.stat(follow_symlinks=False),"st_file_attributes",0)&0x400)
    visits=0
    for directory,dirs,files in os.walk(base,followlinks=False):
        parent=Path(directory)
        parts=parent.relative_to(base).parts
        visits+=1
        if visits>1000:return
        dirs[:]=sorted(d for d in dirs if reference_candidate((*parts,d,"doc.md")) and not linked(parent/d))
        for leaf in sorted(files):
            if count>=REFERENCE_COUNT or budget<=0:return
            if not reference_candidate((*parts,leaf)):continue
            path=parent/leaf
            if linked(path) or not path.is_file() or not path.resolve().is_relative_to(base):continue
            size=path.stat().st_size
            if not 0<size<=min(REFERENCE_FILE,budget):continue
            with path.open("rb") as f:raw=f.read(size+1)
            count+=1;budget-=size
            if len(raw)==size:yield raw

def collect(root,app,known=()):
    picked={};seen=0
    inputs=[]
    for pattern in ("*/skills/**/SKILL.md","*/agents/*/agent-core/skills/**/SKILL.md","*/plugins/installed/*/skills/**/SKILL.md","*/accio-asset-hub/content/skill/**/SKILL.md"):
        inputs.extend((root/"accounts").glob(pattern))
    if app:
        version=json.loads((app/"active.json").read_text(encoding="utf-8-sig"))["active"]
        if not re.fullmatch(r"\d+\.\d+\.\d+",version):raise SystemExit("Invalid active version")
        inputs.extend((app/"versions"/version/"resources"/"wiki-skills").glob("*/SKILL.md"))
    for path in inputs:
        if path.is_symlink() or not path.is_file() or path.stat().st_size>700000:continue
        if not any(path.resolve().is_relative_to(r.resolve()) for r in (root,app) if r):continue
        name=path.parent.name
        if not NAME.fullmatch(name) or any(p.startswith(".gc-") or p in ("node_modules","examples","testdata") for p in path.parts):continue
        seen+=1
        version=re.search(r"_(\d+)\.(\d+)\.(\d+)(?:/|$)",path.as_posix())
        key=(tuple(map(int,version.groups())) if version else (0,0,0),path.stat().st_mtime_ns)
        if name in picked and picked[name][0]>=key:continue
        raw=path.read_text(encoding="utf-8-sig",errors="replace")
        if not raw.strip():continue
        scripts=(path.parent/"scripts").is_dir() or (path.parent/"cli.py").is_file()
        item=describe(name,raw,scripts)
        item["origin"]="installed"
        item["version"]=version[0].rstrip("/").lstrip("_") if version else "local"
        picked[name]=key,item,path.parent,raw
    for _,item,folder,raw in picked.values():
        item["references"]=reference_names(raw,known,local_references(folder))
    return seen,[picked[k][1] for k in sorted(picked)]

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",type=Path,default=Path.home()/".accio")
    ap.add_argument("--app",type=Path)
    ap.add_argument("--output",type=Path)
    ap.add_argument("--tool-catalog",type=Path,help="Optional previously verified tools/list metadata. Only names are read.")
    d=ap.parse_args()
    known={t["name"] for t in json.loads(d.tool_catalog.read_text("utf-8-sig")) if isinstance(t,dict) and type(t.get("name")) is str} if d.tool_catalog else set()
    seen,items=collect(d.root,d.app,known)
    if not items:raise SystemExit("No installed skill descriptions")
    out=d.output or Path(os.environ.get("JUNRU_HOME") or Path(os.environ["LOCALAPPDATA"])/"Junru"/"Workspace")/"playbooks.json"
    if out.resolve().is_relative_to(Path(__file__).resolve().parents[1]):raise SystemExit("Keep the private index out of the repository")
    out.parent.mkdir(exist_ok=True,parents=True)
    tmp=out.with_suffix(".partial")
    tmp.write_text(json.dumps(items,ensure_ascii=False,separators=(",",":")),encoding="utf8")
    os.replace(tmp,out)
    print("Read",seen,"kept",len(items),"1688",sum(x["category"]=="1688" for x in items),dict(collections.Counter(x["mode"] for x in items)))

if __name__=="__main__":main()