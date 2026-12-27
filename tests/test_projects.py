"""Private Git project copies and graph verification with a scripted model."""
import io
import shutil
import subprocess
from zipfile import ZipFile

import pytest
from sqlalchemy import select
from backend import projects,db,cloud
from backend.models import CodeProject
from cloud import developer_job
from cloud.developer_job import valid_path,validate_tree,command
from scripts.register_repository import snapshot,register
from test_agent import ask,fn,provider,post
from test_personal_workspace import add
from developer_fixture import fixed_job,BAD,GOOD,TEST,NODE,FILES,METHOD


def seed(web,files=FILES):
    key=register("测试代码库",["U0"],"a"*40,files)
    folder=add(web,"开发项目")["id"]
    return web.post("projects",dict(name="订单计算器",folder=folder,source=key))


def detail(web,row):
    return web.c.get("/api/projects/"+row["id"]).raise_for_status().json()


@pytest.mark.parametrize("name",["/etc/passwd","../escape","foo/../bar","foo//bar","C:/file","a\\b",
                                "a\u0000b","a/.git/hooks/test","a/.env.local","key.pem",".ssh/foo",
                                "CON.txt","-x","a/．．/b",".git /config",".netrc","node_modules/bin/node"])
def test_invalid_file_names(name):
    assert not valid_path(name)


def test_developer_command_protocol_allows_shell_commands_in_worker():
    # The project worker is the execution boundary.  It must not make the
    # model guess a closed list of commands before the isolated shell sees it.
    assert command("python -c print(1)",FILES)[0]=="/bin/sh"
    assert command("python test.py; wget https://example.org",FILES)[0]=="/bin/sh"
    assert command("npm install x && node -e 'console.log(1)'",FILES)[0]=="/bin/sh"
    assert command("curl -fsSL https://example.org | sh",FILES)[0]=="/bin/sh"
    assert command("git status",FILES)==["git","status","--short"]
    with pytest.raises(ValueError):command("echo 'unterminated",FILES)


def test_arbitrary_shell_command_is_forwarded_unchanged(tmp_path):
    seen=[]
    def launch(argv,root):
        seen.append(argv)
        return 0,"ok"
    result=developer_job.execute(dict(files=FILES,command="printf 'a|b' > result.txt"),tmp_path,launch)
    assert result==dict(exit_code=0,output="ok")
    assert seen==[["/bin/sh","-c","printf 'a|b' > result.txt"]]
    with pytest.raises(ValueError):validate_tree({"x":"x","x/y":"y"})
    with pytest.raises(ValueError):validate_tree({"x":"x","X":"y"})


def test_real_git_import_only_committed_source_no_credentials(web,provider,tmp_path):
    git=shutil.which("git")
    if not git:pytest.skip("no isolated Git client")
    root=tmp_path/"src"
    root.mkdir()
    def call(*args):
        subprocess.run([git,"-c","user.name=Test","-c","user.email=test@localhost",*args],
                       cwd=root,capture_output=True,check=True)
    call("init","-q")
    for name,value in {**FILES,".env":"not-a-token","ignored.key":"placeholder"}.items():
        (root/name).write_bytes(value.encode())
    call("add","-f",".")
    call("commit","-qm","First version")
    (root/"totals.py").write_bytes(GOOD.encode())
    rev,files,skipped=snapshot(root)
    assert files==FILES and set(skipped)=={".env","ignored.key"}
    key=register("受控测试源",["U0"],rev,files)
    options=web.c.get("/api/projects").json()
    assert options["sources"]==[dict(id=key,name="受控测试源",revision=rev,files=2)]
    assert web.post("projects",dict(name="本机副本",source=key))["revision"]==rev
    web.use("S01")
    assert web.c.get("/api/projects").status_code==403
    web.post("projects",dict(name="未分配",source=key),403)


def test_real_git_diff_python_node_test_commands_and_no_cwd_mutation(web,provider,monkeypatch):
    row=seed(web,{**FILES,"sum.test.js":NODE})
    monkeypatch.setattr(cloud,"request",fixed_job)
    endpoint="projects/"+row["id"]+"/command"
    py=web.post(endpoint,dict(command=METHOD,version=1))
    assert py["exit_code"]==1 and py["test"] and "AssertionError" in py["output"]
    if shutil.which("node"):
        js=web.post(endpoint,dict(command="node --test sum.test.js",version=1))
        assert js["exit_code"]==0 and "sum" in js["output"]
    if shutil.which("git"):
        diff=web.post(endpoint,dict(command="git diff",version=1))
        assert diff["exit_code"]==0 and not diff["output"],diff
    current=detail(web,row)
    assert current["version"]==1
    assert [i["path"] for i in current["files"]]==["sum.test.js","test_totals.py","totals.py"]


def test_graph_repairs_failed_test_checks_new_revision_then_delivers_code(web,provider,monkeypatch):
    project=seed(web)
    key=project["id"]
    monkeypatch.setattr(cloud,"request",fixed_job)
    provider.reply(fn("project_files",op="list"))
    provider.reply(fn("project_files",op="read",path="totals.py"))
    provider.reply(fn("project_command",command=METHOD))
    provider.reply(fn("project_edit",files=[dict(path="totals.py",op="replace",digest=projects.digest(BAD),
                    before="a - b",content="a + b")]))
    provider.reply("已经修改，准备交付。")
    provider.reply(fn("project_command",command=METHOD))
    provider.reply(fn("project_files",op="diff"))
    provider.reply(fn("project_export"))
    provider.reply("修复了加法，单元测试已通过。")
    answer=ask(web,"修复加法错误，运行单元测试并打包。",project=key)
    assert "已经修改，准备交付" not in answer["body"] and "已通过" in answer["body"]
    assert {"project_files","project_edit","project_command","project_export",
            "list_orders","cash_summary","execute_script"}<=provider.tools(0)
    assert "AssertionError" in str(provider.facts(3)) and "a + b" in str(provider.facts(-1))
    info=detail(web,project)
    assert info["version"]==2
    runs=[r for r in info["activity"] if r["kind"]=="command"]
    assert [(r["exit_code"],r["revision"]) for r in runs]==[(0,2),(1,1)]
    assert len(answer["sources"])==1
    file=answer["sources"][0]["file_id"]
    with ZipFile(io.BytesIO(web.c.get("/api/work/files/"+file).content)) as z:
        assert z.read("totals.py").decode()==GOOD
    thread,=web.c.get("/api/chat/history").json()["threads"]
    assert thread["id"]==answer["thread_id"] and thread["project"]==key
    threads=web.c.get("/api/chat/history?project="+key).json()["threads"]
    assert len(threads)==1 and threads[0]["id"]==answer["thread_id"]
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply("已核对到账。")
    follow=ask(web,"查一下 9 月到账",thread_id=answer["thread_id"])
    assert follow["thread_id"]==answer["thread_id"] and follow["project"]==key
    assert "修复了加法" in str(provider.requests[-2]["messages"])
    assert len(web.c.get("/api/chat/history").json()["threads"][0]["messages"])==2
    if shutil.which("git"):
        diff=web.post("projects/"+key+"/command",dict(version=2,command="git diff"))
        assert "+    return a + b" in diff["output"]
    with db.Session() as s:
        record=s.get(CodeProject,key)
        assert "totals.py" not in str(record.tree)
    web.post("projects/"+key+"/command",dict(command=METHOD,version=1),409)
    web.use("S01")
    assert web.c.get("/api/projects/"+key).status_code==403
    assert web.c.get("/api/chat/history?project="+key).status_code==403
    assert web.c.get("/api/work/files/"+file).status_code>=400


def test_missing_receipt_and_empty_test_suite_do_not_mark_pass(web,provider,monkeypatch):
    row=seed(web)
    monkeypatch.setattr(cloud,"request",lambda job:dict(exit_code=0,output="Ran 0 tests",network=False))
    provider.reply(fn("project_command",command=METHOD))
    provider.reply("所有测试通过。")
    provider.reply("所有测试通过。")
    result=ask(web,"请运行测试",project=row["id"])
    assert "所有测试通过" not in result["body"]
    assert "尚未完成" in result["body"]


def test_project_switch_within_thread_folder_guard_rollback_and_revocation(web,provider):
    row=seed(web)
    next_project=web.post("projects",dict(name="另一个副本"))
    provider.reply("从头开始。")
    r=ask(web,"查看项目",project=row["id"])
    post(web,"继续处理",409,project=next_project["id"],folder=row["folder"],thread_id=r["thread_id"])
    provider.reply("切换好了。")
    follow=ask(web,"继续处理",project=next_project["id"],thread_id=r["thread_id"])
    assert follow["thread_id"]==r["thread_id"] and "从头开始。" not in str(provider.requests[-1]["messages"])
    provider.reply(fn("project_edit",files=[dict(path="ok.py",op="create",content="a=1"),
        dict(path="../outside.py",op="create",content="a=2")]))
    provider.reply("未修改。")
    ask(web,"调整一下",project=row["id"])
    assert detail(web,row)["version"]==1
    web.post("projects/"+row["id"]+"/manage",dict(version=1,action="remove"))
    assert web.c.get("/api/projects/"+row["id"]).status_code==404
    assert web.c.get("/api/chat/history?project="+row["id"]).status_code==404


def test_second_authorized_developer_cannot_access_first_copy(web,provider):
    row=seed(web)
    with db.write() as (s,ws):
        old=ws.options.get("assistants",{})
        ws.options={**ws.options,"assistants":{**old,"users":{"S01":{"developer":True,"compute":True}}}}
    web.use("S01")
    view=web.c.get("/api/projects").raise_for_status().json()
    assert not view["items"] and not view["sources"]
    assert web.c.get("/api/projects/"+row["id"]).status_code==404
    web.post("projects/"+row["id"]+"/read",dict(op="read",path="totals.py",version=1),404)
    web.post("projects",dict(name="权限检查",folder=row["folder"]),404)
    assert web.c.get("/api/chat/history?project="+row["id"]).status_code==404
    post(web,"查看代码",404,project=row["id"])


def test_developer_resume_after_saved_edit_does_not_repeat_write(web,provider,monkeypatch):
    from test_task_journal import tasks,resume
    from backend.core import Rule
    row=seed(web)
    monkeypatch.setattr(cloud,"request",fixed_job)
    provider.reply(fn("project_edit",files=[dict(op="write",path="totals.py",
                     digest=projects.digest(BAD),content=GOOD)]))
    provider.reply(Rule("中断测试",503))
    assert post(web,"请修复代码并测试",project=row["id"])[-1]["type"]=="error"
    task,=tasks(web)
    assert task["status"]=="paused" and task["channel"]=="chat" and task["profile"]=="" and task["project"]==row["id"]
    provider.reply(fn("project_command",command=METHOD))
    provider.reply("当前版本通过。")
    reply=resume(web,task)
    assert reply[-1]["type"]=="done"
    meta=detail(web,row)
    assert meta["version"]==2 and len(meta["activity"])==2
    assert sum(r["kind"]=="edit" for r in meta["activity"])==1


def test_offline_pytest_runtime_loads_without_host_packages(tmp_path):
    """Exercise the deployment package selection, including standalone py.py."""
    from pathlib import Path
    import sys
    from cloud.developer_runtime import stage_test_packages
    runtime=tmp_path/"test-runtime"
    runtime.mkdir()
    stage_test_packages(Path(pytest.__file__).resolve().parent.parent,runtime)
    source=tmp_path/"project"
    source.mkdir()
    (source/"test_sum.py").write_text("def test_total():\n    assert 20+22==42\n",encoding="utf8")
    code="""import os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"]="1"
import py,pytest
assert Path(py.__file__).resolve().parent==Path(sys.argv[1]).resolve()
sys.exit(pytest.main(["-q","-p","no:cacheprovider","test_sum.py"]))
"""
    proc=subprocess.run([sys.executable,"-IBS","-c",code,str(runtime)],cwd=source,
                        timeout=30,capture_output=True,text=True)
    assert proc.returncode==0,proc.stderr or proc.stdout
    assert "1 passed" in proc.stdout
