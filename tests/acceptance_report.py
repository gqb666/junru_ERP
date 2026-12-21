"""Build an offline release review from named UI test fixtures and a fresh role catalogue."""
from pathlib import Path
import argparse
import json
import os
import shutil
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
ROLE_CHECKS=[
 ("P01","运营","录入线上询盘，分配给销售。订单通过审核后核对来源和成交资料。",[
     ("询盘分配","角色-运营分配"),("核对成交","角色-运营核对"),("1688 智能体","运营1688智能体"),("追问买家","1688询盘追问"),
     ("买家列表","1688买家明细"),("核对对话","1688对话核对"),("手机明细","手机1688明细"),("手机对话","手机1688对话")]),
 ("S01","销售","接收客户并登记订单。另一个销售账号仅看到自己负责的数据。",[
     ("登记订单","角色-销售录单"),("客户跟进","角色-销售跟进"),("销售台账","角色-销售台账"),("其他组销售","角色-其他组销售"),("手机","角色-销售手机")]),
 ("L01","销售组长","审核本组订单。通过后同一张合同在成交表出现一次。",[("订单审核","角色-组长审核")]),
 ("F01","财务","按到账日登记流水和分配合同。可核对跨月余额，页面不展示获客渠道。",[
     ("分配收款","角色-财务回款"),("月末余额","角色-财务跨月余额"),("手机","角色-财务手机")]),
 ("B01","管理层","按签约月看销售，按到账月看回款。使用同一笔订单在两个时间点核对。",[
     ("9 月签约","角色-管理层九月"),("10 月回款","角色-管理层十月"),("手机智能体","管理层1688智能体")]),
 ("A01","系统管理员","配置模型、平台连接、成员与权限。默认没有业务数据的查看权限。",[("配置页面","角色-系统管理员")]),
 ("U0","超级管理员","管理全部模块，核对表权限和三个助手，查看费用与跨月经营结果。",[
     ("管理员权限","角色-超级管理员权限"),("手机权限","角色-手机管理员权限"),("1688 智能体","角色-管理员智能体"),
     ("三店投放","三店广告对比"),("投放计划","投放计划明细"),("商品下钻","投放商品明细"),("引流词","付费引流词"),("三店流量","三店流量对比"),("手机对比","手机三店广告"),("手机趋势","手机流量趋势"),("平台连接","三家店铺授权"),("手机授权","手机店铺授权"),("工具目录","外部工具目录"),("技能权限","技能关联权限"),("实查页面","店铺实查样例"),("手机实查","移动实查样例"),
     ("历史投放","君如联营投放"),("历史转化","君如联营转化"),("结果复核","角色-负责人复核"),("跨月调减","跨月产品调减"),("补录清单","线上数据待补清单"),("手机清单","手机待补清单"),
     ("广告监测","广告监测表"),("工具对比","广告工具对比"),("月度趋势","线上月度趋势"),("图表与 Excel","聊天出图和工作簿")]),
]

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--roles",type=Path,required=True)
    ap.add_argument("--workbench",type=Path,required=True)
    ap.add_argument("--dest",type=Path,required=True)
    opts=ap.parse_args()
    if opts.dest.resolve().is_relative_to(ROOT):raise SystemExit("Choose a folder outside the source tree")
    with tempfile.TemporaryDirectory(prefix="junru-accept-",ignore_cleanup_errors=True) as sample:
        os.environ.update(JUNRU_SQLITE="sample",JUNRU_HOME=sample,JUNRU_TRIAL="1")
        sys.path.insert(0,str(ROOT))
        from backend import app,db,gateway,config
        from backend.models import User
        assert config.HOME==Path(sample) and db.engine.dialect.name=="sqlite"
        db.init()
        images=opts.dest/"预览"
        images.mkdir(exist_ok=True,parents=True)
        entries=[]
        with db.Session.begin() as s:
            s.add(User(id="A01",name="测试管理员",username="role-admin",team="技术组",department_id="management",role="admin"))
            s.flush()
            tools=gateway.capabilities(s.get(User,"U0"))
            for key,label,notes,shots in ROLE_CHECKS:
                u=s.get(User,key)
                caps=[t["id"] for t in gateway.capabilities(u)]
                photos=[]
                for text,name in shots:
                    source=(opts.roles if name.startswith("角色-") or "1688" in name else opts.workbench)/(name+".jpg")
                    if not source.is_file():raise ValueError("Missing fixture "+name)
                    shutil.copyfile(source,images/source.name)
                    photos.append([text,name,"手机" in name or "移动" in name or "跨月余额" in name])
                entries.append(dict(id=u.role,name=label,note=notes,tools=caps,base=len(gateway.catalog_for(u)),shots=photos))
        data=json.dumps(dict(version=app.BUILD,roles=entries,tools=tools),ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
        source=Path(__file__).with_name("acceptance_view.html").read_text(encoding="utf8")
        result=source.replace("@@DATA@@",data)
        target=opts.dest/"功能验收.html"
        target.write_text(result,encoding="utf8")
        print(app.BUILD,len(tools),"tools",len(entries),"roles",sum(len(r["shots"]) for r in entries),"screenshots")
        db.engine.dispose()

if __name__=="__main__":main()
