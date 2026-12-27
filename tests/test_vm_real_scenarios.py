"""Representative production-profile tasks that must use the shared VM."""
import base64
import json
import zlib

from backend import cloud, runtime_env
from test_agent import ask, fn, provider


def vm_requests(monkeypatch):
    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "1")
    jobs=[]
    def request(job):
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        jobs.append(raw)
        return dict(exit_code=0, output="脚本完成\n", network=False, installed=[], files=[], versions={})
    monkeypatch.setattr(cloud, "request", request)
    return jobs


def test_ppt_training_request_uses_generic_vm_script(web, provider, monkeypatch):
    jobs=vm_requests(monkeypatch)
    provider.reply(fn("execute_script",code="print('build ppt with python-pptx')"))
    provider.reply("已完成。")
    result=ask(web,"制作销售培训 PPT",access_mode="full")
    assert result["type"]=="done" and jobs[0]["environment"]==runtime_env.environment_key()
    assert provider.tools(0) & {"execute_script","project_shell"}
    assert not provider.tools(0) & {"create_presentation","create_document","create_workbook","run_python"}


def test_excel_request_uses_generic_vm_script(web, provider, monkeypatch):
    jobs=vm_requests(monkeypatch)
    provider.reply(fn("execute_script",code="print('write xlsx with openpyxl')"))
    provider.reply("Excel 已生成。")
    result=ask(web,"生成 Excel 报表",access_mode="full")
    assert result["type"]=="done" and jobs[0]["command"]=="python3 .junru_inline.py"


def test_image_request_uses_generic_vm_script(web, provider, monkeypatch):
    jobs=vm_requests(monkeypatch)
    provider.reply(fn("execute_script",code="print('draw png')"))
    provider.reply("图片已生成。")
    result=ask(web,"绘制一张 PNG 图",access_mode="full")
    assert result["type"]=="done" and jobs[0]["network"] is False


def test_batch_calculation_request_uses_generic_vm_script(web, provider, monkeypatch):
    jobs=vm_requests(monkeypatch)
    provider.reply(fn("execute_script",code="print('aggregate rows and emit csv')"))
    provider.reply("批量计算完成。")
    result=ask(web,"批量汇总这些数据并导出 CSV",access_mode="full")
    assert result["type"]=="done" and jobs[0]["environment"]==runtime_env.environment_key()


def test_vm_script_failure_is_retried_by_the_agent(web, provider, monkeypatch):
    monkeypatch.setenv("JUNRU_VM_ONLY_EXECUTION", "1")
    jobs=[]
    def request(job):
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        jobs.append(raw)
        if len(jobs)==1:
            return dict(exit_code=1, output="ModuleNotFoundError: No module named 'pptx'", network=False,
                        installed=[], files=[], versions={})
        return dict(exit_code=0, output="修复后完成\n", network=False, installed=["python-pptx"], files=[], versions={})
    monkeypatch.setattr(cloud,"request",request)
    provider.reply(fn("execute_script",code="import pptx\nprint('broken')"))
    provider.reply(fn("execute_script",code="print('fixed')"))
    provider.reply("已修复并完成。")
    result=ask(web,"运行一个会自动修复依赖的 PPT 脚本",access_mode="full")
    assert result["type"]=="done" and len(jobs)==2
