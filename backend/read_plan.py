"""Model-generated request lists. Python can describe reads but never obtains a session."""
import json
from jsonschema import Draft202012Validator
from . import ai_access,agent_tasks,cloud,config,db,remote_mcp,shop_batch,shop_discovery,tool_recovery
from .core import Rule,need

NAME="batch_read_tools"
LABEL="编排批量查询"


def readonly(turn,name):
    return name in turn.external and turn.external[name]["spec"].get("readonly") is True


def choices(turn):
    return sorted(k for k in turn.allowed if readonly(turn,k) or k==shop_discovery.READ or
                  k in shop_batch.READS or k in ("list_deals","list_orders","list_inquiries","list_payments",
                   "sales_summary","inquiry_summary","cash_summary","receivables") and tool_recovery.readonly(k))


def capability(tool,turn):
    return tool(NAME,"用本轮编写的 Python 生成独立的只读请求。print 输出一个 JSON 数组，"
        '每项为 {"name":"工具名","arguments":{参数}}。data 为 data_json 或本轮查询结果。系统逐条执行并返回，'
        "再用 execute_script 处理结果。工具调用共用剩余额度。可选工具为 "+"、".join(choices(turn)),
             dict(code=dict(type="string",minLength=1,maxLength=120000),source=dict(type="string",enum=["provided","results"]),
             data_json=dict(type="string",maxLength=256000)),["code"])


def run(turn,args,records):
    from . import agent_flow
    with db.Session() as s:
        u=turn.verify(s)
        need(ai_access.permitted(u,"run_python"),"计算权限已变化。",403,"FORBIDDEN")
    invalid="请检查批量查询。脚本须输出只读工具名和对应参数组成的 JSON 数组。"
    try:
        using=args.get("source")=="results"
        need(not (using and "data_json" in args),invalid,422,"TASK_INPUT")
        data=agent_tasks.results(records,queries_only=True) if using else json.loads(args.get("data_json","null"))
        json.dumps(data,allow_nan=False)
        from . import execution_profile, project_shell
        result=(project_shell.require_inline_success(project_shell.run_inline(turn,args["code"],data))
                if execution_profile.vm_only()
                else cloud.request(dict(action="python",entry="tables",code=args["code"],data=data)))
        requests=json.loads(result["stdout"])
        size=len(json.dumps(requests,allow_nan=False,ensure_ascii=False).encode())
        need(isinstance(requests,list) and requests and size<=192000,invalid,422,"TASK_INPUT")
        options=choices(turn)
        seen=set()
        pending=[]
        for row in requests:
            need(isinstance(row,dict) and set(row)=={"name","arguments"} and row["name"] in options and
                 isinstance(row["arguments"],dict),invalid,422,"TASK_INPUT")
            key,values=row["name"],row["arguments"]
            if key in turn.external:
                spec=turn.external[key]
                remote_mcp.validate(spec,values)
                schema=spec["spec"]["schema"]
                # Never resolve references to remote schemas.
                need('"$ref"' not in config.serialize(schema) and '"$dynamicRef"' not in config.serialize(schema) and
                     Draft202012Validator(schema).is_valid(values),invalid,422,"TASK_INPUT")
                need(not using,"外部 MCP 批量请求请仅传用户指定的参数，不转发内部查询结果。",422,"TASK_INPUT")
            else:
                need("progress" not in values,invalid,422,"TASK_INPUT")
                if key==shop_discovery.READ:
                    from . import agent_runtime
                    agent_runtime.validate(turn,key,values)
            signature=json.dumps(row,sort_keys=True,ensure_ascii=False)
            if signature not in seen:
                seen.add(signature)
                pending.append(row)
        need(len(pending)<=agent_flow.MAX_CALLS-turn.attempts,"查询数量超过剩余额度，请合并日期或改用按区间读取。",422,"TASK_INPUT")
    except (ValueError,TypeError,RecursionError):
        raise Rule(invalid,422,"TASK_INPUT") from None
    turn.checkpoint()
    return dict(summary=f"已编排 {len(pending)} 次读取",requests=pending)


def schedule(turn,data):
    # Only this function sets the parallel group tag, never the model.
    return [dict(name=row["name"],arguments=row["arguments"],caption="",
                 parallel=readonly(turn,row["name"]) or row["name"]==shop_discovery.READ)
            for row in data["requests"]]
