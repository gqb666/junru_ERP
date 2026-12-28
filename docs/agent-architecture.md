# 君如协同 4.5.0 · 对话与执行

## 2026-12-28 主线热修复状态

当前主线为 `bf835427c71119a58f7c747904f19ad7e839fc28`。本次补充了业务表写入链路的回归修复。

- 当前月份的批量查询超过最近可结算日期时自动截断到前一日，避免把整月请求误报为期间无效。
- 用户明确要求填写业务台账并且已取得来源数据时，运行时把 `fill_business_table` 置于最高优先级，禁止继续无关技能或口径探索。
- `ad_batch` 会剥离模型展示元数据，只把允许的业务字段传入接口，并保留原始输入行，避免派生字段再次触发严格写入校验。
- DSML/XML 控制包不会进入公开答复。旧历史记录仍保留原始加密数据，展示层会按协议过滤旧泄漏内容。
- 定向后端 34 项、DSML 相关 14 项、发布检查 11 项和前端构建已通过。完整浏览器批量写入回归曾在大批量明细读取阶段停止，不能把它记为完整端到端成功。

## 4.3.5 的调用路径

```mermaid
flowchart LR
  U[用户选择助手] --> H[按频道和角色拉取历史]
  H --> L[LangGraph 请求模型]
  L --> C[多套工具和技能清单]
  C --> A[本地适配或外部 MCP]
  A --> R[收集数据和错误]
  R -->|部分重复请求会关闭工具| L
  A -->|要求确认| X[从聊天入口重新提问]
  L --> D[保存文字答复]
  D --> T[任务中心另算状态]
```

已观察到三类问题。首次确认时尚无会话记录，旧流程可能找不到原任务。重复查询可能连同其他工具一起关闭。保存一条回复也可能让没有生成文件的任务显示为完成。

## 4.5.0 的调用路径

```mermaid
flowchart TD
  H[统一会话标题索引] -->|打开原助手和 SessionID| S[复核身份、角色、模型和项目]
  S --> M[模型选择下一步]
  M -->|选择工具| R[ToolRegistry 和 AgentKernel]
  R -->|可直接执行| T[授权查询、脚本、工作区或远程 MCP]
  R -->|需要确认| A{本次交互的批准模式}
  A -->|请求批准| W[保存原始参数和任务版本]
  A -->|完全访问| J[复核授权和任务状态，写入自动批准记录]
  J --> T
  W -->|明确批准原操作| S
  S -->|恢复已确认的调用| R
  T --> P[核对回执和产物]
  P -->|错误位置、可更正引用或已核数据| C[按预算整理模型上下文]
  C --> M
  M -->|准备答复| V[核对明确承诺和实际结果]
  V -->|仍可补齐| M
  V -->|答复、交付、缺口或待核实| D[保存原会话、任务状态和可见来源]
  D --> B[聊天、任务中心和工作流]
```

### 业务导航与智能体会话

`Shell` 始终保留业务分组导航、顶栏与账号菜单。主导航只有一个「智能体」入口。进入后，`AgentPanel` 上部的 `AgentNavigation` 按成员权限列出功能，下部显示有权访问的会话历史。已分配 1688 助手的成员沿用原频道和会话。缺少聊天权限时仍可打开其他已授权功能。切回业务表时卸载二级导航，业务表使用整个内容区。会话状态由 `ConversationProvider` 管理，`WorkspaceProvider` 管理草稿、附件和历史栏开关。主导航的展开状态由 `Shell` 独立管理。组件按登录身份与权限范围重建。标题索引在切页时复用，进入具体会话时仍重新鉴权，已过期的页面请求和较早的会话读取会被取消。

技能库的目录选择仅传递注册编号。服务端检查用户能否读取对应技能，在后续执行前复核版本。模型通过现有 `load_skill` 按需读取文档，写工具根据本次对话选择处理确认。文件页只向当前草稿加入本人可用的文件引用。

### 员工看到的变化

- [会话导航](../backend/thread_index.py)只汇总当前用户能打开的标题、状态和归属。点击后按原来的助手、店铺范围和会话号取正文。按助手分组和按最近时间排列共用数据。历史正文不跨角色拼接。
- [修订](../backend/response_edits.py)保存加密版本。编辑内容不会覆盖原文，也不会被自动发给模型。点击「带入输入框」后仍由员工决定是否发送。删除会话时清除修订内容。
- [图表明细](../backend/excel.py)按已交付文件定位原行。重复的分类文字不能代替行号。文件已删除或不再可见时无法打开明细。

### 如何继续执行

- 模型从[授权目录](../backend/model_catalog.py)选择直接回答、规划、查询、委派或编写脚本。技能只提供方法。模型可对长参数按需展开，同一轮中复用相同条件下已经查过的结果。
- [局部更正](../backend/call_edits.py)仅能引用本轮同一工具的可修复失败记录。更正后的完整参数再次进入解析、权限和执行检查。只读瞬态重试和模型改参是两个独立动作。权限失效会阻止继续调用。
- [批准模式](../backend/write_policy.py)只由交互客户端的 `access_mode` 提供。默认 `ask`，明确选 `full` 后，内核才对已经授权的 `ASK` 工具自动放行。`DENY` 和运行时授权检查不变。只读协作者、工作流和历史消息不能继承自动批准。已暂停的操作即使切换到完全访问，也仍需原确认编号和任务版本。
- [公网访问](../cloud/https_relay.py)对每个请求重新验证目的地址，网关按解析后的公网地址建立连接。项目命令通过临时 HTTP/HTTPS 代理出网。原生搜索和网页读取独立运行，重定向后重新解析目标并验证 TLS 主机名。
- [任务日志](../backend/task_journal.py)保存确认前的任务和回执。等待时不执行。确认绑定本人、会话、工作区、工具、参数及版本。已知成功的写入不重放，结果不明的写入保留待核实状态。执行中追加的要求在可处理的位置纳入同一任务。
- [交付校验](../backend/deliverables.py)回读文件。工作簿核对工作表、数据行、字段及可识别的公式错误。交付状态随原 SSE 的 `done` 事件返回。工作流可按步明确要求查询结果、运行计算或文件，缺少指定回执不会进入下一步。
- [上下文](../backend/context_compaction.py)对发给模型的文本副本做增量整理。默认以 1 MiB 为文字预算，85% 触发，计入工具定义，图片按上传规则单独限量。保留最近对话、关键条件、未完成目标及回执索引。授权范围内可以按会话轮次或本轮回执编号回读。该预算以 UTF-8 字节计量，实际模型的 token 上限另受服务商限制。

### 复现方法

- [跨页面导航流程](../tests/ui_navigation.py)使用同一份模拟会话，在业务表、对话和五个工具页之间逐个点击并返回。检查草稿和附件隔离、任务所属会话、浏览器前进后退、延迟回执、窄屏按钮和两种主题。构建完成后运行 `python -B -m pytest -q -p no:cacheprovider tests/ui_navigation.py`。
- [端到端会话流程](../tests/ui_conversations.py)在临时 SQLite 上用浏览器点击与下载，覆盖混排历史、置顶、切换、运行时补充、停止续做、确认、工作簿版本和隔离预览。先构建 web，再显式运行 `python -B -m pytest -q -p no:cacheprovider tests/ui_conversations.py`。本机需有 Node.js、Playwright 和 Chrome。可通过 `JUNRU_EVIDENCE` 指定截图输出目录。
- [五类模拟任务](../tests/agent_observations.py)可用 `python -B -m pytest -q -s -p no:cacheprovider tests/agent_observations.py` 复测。每类三种表述，固定模型事件和数据，记录模型请求及工具调用次数、请求字节、进度、第一份可用结果、首段正文、可下载时间和结束时间。只测本地运行时行为，不能据此评估真实模型决策、计费或公网速度。
- [工作簿版本](../backend/workbook_revisions.py)按本会话、工作区和成员授权选择已有成品。补列时另存，重新核对原表结构和公式缓存。[文件架](../backend/artifacts.py)在校验通过前隐藏新成品，失败的文件不会出现在下载列表。

### 边界

执行过程展示真实调用和可公开的步骤说明。知识库客服只有在本轮明确要求且具备相应权限时才可查内部台账。聊天外部资料和附件仅作输入。批准模式仅改变工具确认步骤。店铺授权、凭据隔离、可见引用复核和写前记录沿用原边界。每次提问共用 120 次模型请求和 120 次工具调用的额度。

系统能验证明确的交付项及执行结果。自然语言中没有被模型识别或纳入计划的要求，仍需通过实际数据和文件核对。模型接入质量、网络、店铺数据质量和对客判断需在相应环境另行评测。

### 近期核心架构演进（2026-12-28）

1. **核心运行时解耦（`backend/agent_core/`）**：将 `TokenUsage / UsageTracker`（模型真实 Token 窗口与缓存命中统计）、`DoomLoopDetector`（含跨只读调用的同类错误预算熔断）、`EventStreamBroker`（任务级单调 `event_id` 环缓冲与 `GET /api/tasks/{key}/events` SSE 断线重连续播）及 `cache`（KV-Cache 稳定前缀拼装）抽离为无框架/无业务依赖的纯 Python 包。
2. **原生化与去条条框框**：
   - `chat_model.stream` 保留并回传多轮 `reasoning_content`（解决 DeepSeek/Qwen/Kimi 思考模型多轮工具调用退化），并通过 `stream_reasoning=True` 向前端实时流式推送思考过程（自动展开、滚动跟随、完成后自动折叠）。
   - `model_catalog.select` 暴露完整原生 JSON Schema（不再裁剪参数描述）；`tool_recovery.stops_scope` 仅在真实授权/冲突类错误时停止，不再一刀切锁死整轮工具；移除回答扣留（`hold`）与 `vm_only` 模式下过时的 `"不要用未安装的第三方库"` 提示。
   - `cloud/project_shell.py` 放开输出截断而不强杀进程（保留头 24KB + 尾 80KB）、移除 `pip install --only-binary=:all:` 限制；`write_policy.py` 默认放行隔离 VM 内原生文件/Shell/装包操作，仅对外部写副作用与业务台账写入保留确认策略。
3. **关键缺陷修复与扩展模块一键导入**：
   - `chat_protocol.py` 兼容双/多全角竖线 DSML（`<｜｜DSML｜｜ calls>`）；`chat.outcome` 与 `business_command.py` 统一 `summary/message` 修复 `fill_business_table` 写入后 `KeyError('summary')`；`upload_validation.py` 放行标准 OOXML `printerSettings*.bin` 并在拦截时输出具体部件名。
   - `mcp_import.py`、`add_mcp` 与 `POST /api/personal/import-mcp-batch` 支持 `mcpServers / servers / mcp`、单服务对象、JSONC 注释、非 Bearer 鉴权头、对话内直接粘贴 JSON 导入及前端「一键测试并全部导入」；
   - `skill_packages.py`、`POST /api/personal/skill-package-batch`、`POST /api/personal/skill-from-url` 及 `project_shell.py` 实现 20 MB / 600 文件上限、技能库顶栏「导入技能包」一键入口、从 GitHub/HTTPS 链接直接拉取、多技能 ZIP「一键导入全部」，以及选中技能后自动将配套脚本挂载到工作区 `skill/` 目录；
   - `GET /api/work/cli`、`POST /api/work/cli/install` 与 `SkillCenter.tsx` 新增 Web 端「工作区 CLI 工具箱」一键查看与安装 `pip/npm` 命令。
4. **流式 Shell 终端、Token 状态栏、即时 Steering 与彻底解除 VM 人为限制**：
   - `cloud/sandbox.py`、`cloud/developer_worker.py`、`cloud/project_shell.py`、`backend/cloud.py` 与 `AgentSteps.tsx` 打通 Unix Socket NDJSON 流式 `tool_output` 事件，运行 `project_shell` 时在步骤卡片内实时滚屏展示 stdout/stderr 终端输出。
   - 彻底移除 `project_shell` 与 `cli_job` 中「联网与内部数据/输入文件不能同时使用」的互斥限制；联网模式下同样开启缺包自动补装；单次 Shell 超时放宽至 180s（Socket 200s），导出成品上限提升至 16 MB、附件/成品库上限提升至 20 MB、Nginx `client_max_body_size` 提升至 25m、Socket 传输上限提升至 24 MB。
   - `project_shell.require_inline_success` 报错时直接透出真实退出码与脚本 stderr/stdout 末尾 1500 字（不再盲报失败）；`shop_batch._coerce_script_output` 取消强制 `{title, columns, rows}` 输出限制，自动兼容对象数组、键值 JSON、纯文本/Markdown 输出及超 31 字表名。
   - `Turn.save` 持久化每轮 `usage` 快照，`AgentSteps.tsx` 头部展示 Token 总量、缓存命中率与上下文窗口悬浮明细。
   - `agent_graph.py` 在模型思考/正文流式期间检测到 `turn_updates.pending` 时立即软中止陈旧生成并切换至用户最新补充指令；审批卡片新增「本对话自动允许」一键切入完全访问并继续。


