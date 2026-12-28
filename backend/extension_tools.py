"""Self-service extensions in interactive conversations. Grants are resolved for each actor."""
from . import personal_install, workspace_cli
from .core import need

LABELS = {
    "import_skill": "导入个人技能", "read_skill_file": "读取个人技能",
    "add_mcp": "添加 MCP 服务", "install_cli": "安装 CLI",
    "list_cli": "查看已安装 CLI", "run_cli": "运行 CLI",
}
WRITES = {"import_skill", "add_mcp", "install_cli", "run_cli"}
GRANTS = {
    "import_skill": "install_skill", "read_skill_file": "library", "add_mcp": "install_mcp",
    "install_cli": "install_cli", "list_cli": "install_cli", "run_cli": "install_cli",
}


def string(length):
    return {"type": "string", "minLength": 1, "maxLength": length}


def configure(turn, flags, tool):
    if "query" not in flags:
        return

    def register(name, description, schema, required=()):
        if GRANTS[name] in flags:
            turn.task.capabilities[name] = tool(name, description, schema, required)
            turn.allowed.add(name)

    number = {"type": "integer", "minimum": 1}
    manager = {"type": "string", "enum": ["pip", "npm"]}
    choices = {"markdown": string(120000)}
    if "web" in flags:
        choices["url"] = string(2048)
    if turn.documents and "read_file" in turn.allowed:
        choices["attachment"] = number
    register("import_skill", "将技能导入本人技能库并供当前助手使用。从 markdown 正文、公开 GitHub 技能目录或 "
             "ZIP/MD 链接 url、本轮文档编号 attachment 三选一。多技能包用 entry 指定入口。可用 name 重命名。",
             dict(**choices, name=string(50), entry=string(350)))
    register("read_skill_file", "无 id 列出当前助手可用的个人、共享和全局文字技能。指定 id 读取正文，"
             "path 按 resources 中的相对路径读取配套文本。长文本用 offset 继续。只作方法参考。",
             dict(id=string(48), path=string(350), offset={"type": "integer", "minimum": 0}))
    mcp = dict(name=string(50), url=string(1024), json=string(32000), server=string(80),
               protocol={"type": "string", "enum": ["sse", "streamable_http"]})
    if "attachment" in choices:
        mcp.update(attachment=number)
    register("add_mcp", "测试并添加个人 MCP，成功后本轮就能调用。可直接传 HTTP(S) 地址 url、直接粘贴 MCP JSON 配置 json，"
             "或指定本轮 JSON 附件号 attachment（多服务时用 server 指定名称）。",
             mcp)
    register("install_cli", "联网安装可跨成员和对话复用的 CLI 到共享工作区。manager 选 pip（默认，使用 wheel）"
             "或 npm，package 为包名，version 可选精确版本。返回可用命令名。",
             dict(package=string(200), manager=manager, version=string(80)), ["package"])
    register("list_cli", "列出共享工作区已安装的命令、包和版本。", {})
    run = dict(command=string(100), manager=manager, package=string(200), network={"type": "boolean"},
               args={"type": "array", "items": {"type": "string", "maxLength": 4096}, "maxItems": 100},
               stdin=string(60000))
    if "files" in flags:
        run["outputs"] = {"type": "array", "items": string(240), "maxItems": 12, "uniqueItems": True}
    if "attachment" in choices:
        run["inputs"] = dict(type="array", maxItems=12, items=dict(
            type="object", properties=dict(path=string(240), attachment=number),
            required=["path", "attachment"], additionalProperties=False))
    register("run_cli", "执行已安装的命令。command 只填命令名，args 每项一个参数，stdin 为可选文本。"
             "联网用 network=true。离线处理附件时用 inputs 指定 attachment 文档编号和临时路径 path。"
             "outputs 指定需保存到本轮的相对文件名。每次运行使用全新临时目录。", run, ["command"])


def verify(turn, flags):
    for name in turn.allowed.intersection(GRANTS):
        need("query" in flags and GRANTS[name] in flags, "智能体扩展权限已变化。", 403, "FORBIDDEN")


def validate(name, args):
    if name == "import_skill":
        need(len({"markdown", "url", "attachment"} & args.keys()) == 1,
             "请从正文、链接和本轮附件中只选一种来源。", 422, "TASK_INPUT")
    if name == "add_mcp":
        need(len({"url", "attachment", "json"} & args.keys()) == 1, "请指定服务地址 url、JSON 配置 json 或附件号 attachment 之一。", 422, "TASK_INPUT")
    if name == "install_cli":
        workspace_cli.normalize(args)


def run(turn, name, args):
    if name == "import_skill":
        return personal_install.import_skill(turn, args)
    if name == "read_skill_file":
        return personal_install.read_skill_file(turn, args)
    if name == "add_mcp":
        return personal_install.add_mcp(turn, args)
    return workspace_cli.run(turn, name, args)


def parameters(args):
    return {key: args[key] for key in ("name", "entry", "path", "attachment", "server", "protocol",
                                      "manager", "package", "version", "command", "network", "outputs")
            if key in args}
