# 君如协同统一 Agent 架构审计与重构方案

## 审计结论

当前系统已经有 `AgentKernel`、LangGraph、`ToolRegistry` 和任务检查点，但实际请求仍由多套旧路径共同决定。模型看到的是业务专用工具、技能工具、云端 Python、项目 Shell 和办公工具的混合目录，执行后端也不统一。这造成了几个直接问题。

- PPT、Excel、Word 走原生办公工具，脚本任务走 `run_python`，项目任务走 `project_shell`。模型无法用一条稳定的执行路径完成任务。
- `run_python` 仍调用 `cloud.request(action="python")`，没有进入共享虚拟机。
- 失败恢复依赖工具名和错误码分支。一个办公工具失败后，模型可能切换到云端 Python，导致任务目标漂移。
- `agent_graph.py` 仍直接协调大量业务模块，`agent_runtime.py` 仍承担工具定义、技能提示和办公分流。
- 浏览器断开后的任务依靠 Web 进程内后台任务，进程重启后只能从检查点恢复，缺少独立执行队列。
- 前端虽然能展开工具详情，但公开进度、工具 I/O、恢复状态仍由多套事件结构拼接。

## 当前架构

```mermaid
flowchart LR
  UI[Chat / Agent UI] --> HTTP[SSE chat.send]
  HTTP --> CHAT[backend.chat Turn]
  CHAT --> GRAPH[LangGraph agent_graph]
  GRAPH --> FLOW[agent_flow model loop]
  FLOW --> CATALOG[业务工具 + 技能 + 办公工具 + run_python + project_shell]
  CATALOG --> SHOP[1688 / ERP adapters]
  CATALOG --> PY[cloud-python analysis]
  CATALOG --> SHELL[project_shell sandbox]
  CATALOG --> OFFICE[office_job native adapters]
  GRAPH --> JOURNAL[task_journal checkpoint]
  JOURNAL --> UI
```

## 目标架构

```mermaid
flowchart LR
  UI[Unified Chat Workbench] --> EVENTS[Event Stream + Durable Task ID]
  EVENTS --> DAEMON[Agent Worker]
  DAEMON --> KERNEL[Generic Agent Kernel]
  KERNEL --> MODEL[Model provider]
  KERNEL --> REGISTRY[Minimal Tool Registry]
  REGISTRY --> VM[Shared persistent execution VM]
  VM --> SHELL[POSIX shell / Python / Node / curl / npm / pip]
  VM --> FILES[Shared workspace and artifacts]
  REGISTRY --> CONNECTORS[ERP / 1688 / MCP adapters]
  CONNECTORS --> VM
  KERNEL --> JOURNAL[Durable event journal and checkpoints]
  JOURNAL --> EVENTS
```

## 重构原则

1. 模型拥有意图识别、计划、脚本编写、工具选择、错误修复和完成判断。
2. 产品只提供通用能力，不为 PPT、Excel、Word 或某个业务问题写专用编排分支。
3. 所有代码执行和文件生成进入同一个共享虚拟机。`run_python`、技能脚本和办公生成不能再走独立分析容器。
4. ERP 和 MCP 作为连接器，由模型决定何时调用。连接器返回结构化数据，脚本在虚拟机中负责合并、计算和交付。
5. 权限只在执行边界复核。员工权限决定是否能进入虚拟机、联网、读写业务连接器和发布文件，不改变模型的推理流程。
6. 浏览器只是事件订阅者。任务由持久 Worker 执行，浏览器退出不会取消任务。
7. UI 展示公开执行说明、调用参数、工具回执、错误和修复。模型隐藏思维链、凭据和内部控制数据不进入客户端。

## 分阶段实施

### 阶段 A 统一执行后端

- 已新增共享虚拟机目录和 `project_shell.run_inline`。
- 将 `execute_script` 和程序文件生成切到共享虚拟机。
- 生产默认 `JUNRU_VM_ONLY_EXECUTION=1`，不再向模型暴露原生办公工具。
- 保留兼容开关，迁移测试完成后删除旧办公工具路径。

### 阶段 B 收拢模型工具目录

- 模型默认目录只保留 `project_shell`、文件、ERP/MCP 连接器、任务计划和共享技能入口。
- 删除 `create_presentation`、`create_document` 等成品工具的模型暴露。
- 将技能入口改成虚拟机中的可读目录和脚本，不再在 Web 进程中直接运行技能。

### 阶段 C 持久 Worker

- 把 `DetachedChatStream` 的生产者移到独立 Worker。
- Web 只写入任务并订阅事件，Worker 通过 lease、heartbeat 和 checkpoint 运行。
- 重启、浏览器退出、网络断开都只影响订阅，不影响任务。

### 阶段 D 统一事件和验收

- 统一 `task.created / model.progress / tool.request / tool.result / task.repair / task.completed` 事件。
- 前端只消费事件，不从多个历史结构推测状态。
- 增加通用任务验收，覆盖脚本计算、PPT 生成、Excel 生成、联网安装依赖、工具报错重试和断线恢复。

## 当前未完成边界

- 持久 Worker 仍需要从 Web 进程内后台任务迁移为独立服务。
- 技能脚本仍有一部分通过 Web 进程执行，需要迁移到共享虚拟机。
- 兼容开关关闭后，旧版办公工具测试需要改成验证“模型脚本生成文件”。
