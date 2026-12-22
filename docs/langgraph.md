# 君如协同智能体编排

3.6.0 使用 LangGraph 1.3.5。业务聊天、1688 智能体和两类自定义智能体共用 `junru_chat`，智能录单使用独立的 `junru_entry`。本机和试用站执行相同的图。模型地址、账号授权、技能、MCP 连接及历史仍由君如协同管理。

## 聊天

[聊天流程实现](../backend/agent_graph.py)使用 [LangGraph StateGraph](https://docs.langchain.com/oss/python/langgraph/graph-api) 定义节点和条件边。图在进程启动时编译，每次提问都会创建独立的运行上下文。

```mermaid
flowchart TD
    A[核对会话权限] --> M[请求模型一次]
    M -->|选择工具| P[划分执行批次]
    M -->|调整请求后重试| M
    M -->|回复完整| S[保存会话]
    M -->|文字整理失败且有已核实结果| F[显示可核对的结果]
    F --> S
    P --> R[核对本批参数与范围]
    R --> T[执行本批工具]
    T -->|只读调用暂时失败| Y[复查权限后重试失败项]
    T -->|本批处理完毕| C[按请求顺序归集结果]
    Y --> C
    C -->|还有下一批| R
    C -->|本轮工具已处理| V[核对结果与剩余额度]
    V --> M
```

| 节点 | 职责 |
| --- | --- |
| `authorize` | 再次核对账号、角色、模型分配、技能和店铺范围 |
| `model` | 调用一次配置的模型，通过条件边选择工具、重试、整理结果或保存 |
| `plan_batches`、`resolve_batch` | 拆分时间范围，识别依赖，按当前会话解析业务对象，复用已查结果 |
| `tools` | 使用原有 MCP 执行入口。独立查询按个人并发数运行，依赖上批结果的请求等待归集 |
| `retry_reads` | 在额度内重新核验权限，仅重试本批出现临时错误的只读项 |
| `collect`、`review` | 保证先发请求先归集，更新买家序号、对象、历史和文件来源，决定能否继续调用工具 |
| `fallback` | 模型无法完成文字说明时，按已有证据展示结果或已生成的下载入口 |
| `save` | 重新核对授权和会话版本，沿用加密格式保存。图正常结束后才发送完成事件 |

以三店广告表为例，模型先选择投放查询。归集结果后，模型可以调用制表工具。Excel 已经生成时，如果模型给出的最后一段说明过长，恢复步骤只补答复。查询结果、文件权限和模型请求都按原有规则核对。

[模型适配层](../backend/agent_flow.py)一次执行一个计量请求。每次提问最多 60 次模型请求、60 次工具调用，实际重试同样计数。LangGraph 内部节点的步数单独计算，避免流程分批后提前终止。[并发调度](../backend/query_runtime.py)继续跨会话共用成员名额，店铺连接全站最多 3 路。权限撤销会取消相关请求。

## 智能录单

[录单流程实现](../backend/entry_graph.py)按请求号和内容指纹检查是否已有草稿。命中时读取原草稿。新请求经模型分类和提取，在事务内重新检查当前成员、模型与业务权限，核对记录后生成待确认草稿。

```mermaid
flowchart LR
    A[核对权限与请求号] -->|已有草稿| B[返回已有草稿]
    A -->|新请求| C[模型分类与字段提取]
    C --> D[复核并保存待确认草稿]
```

流程结束后由用户确认登记，订单审核、财务核款和店铺授权仍走各自的业务流程。重复提交同一请求不会重复调用模型或重复生成草稿。

## 运行数据与恢复范围

- `ChatState` 和 `EntryState` 只传递路由、计数和阶段状态。图片、模型输入、原始工具参数、临时对象和响应内容保留在本次请求的上下文中。外部追踪关闭。
- 仅将[自定义流事件](https://docs.langchain.com/oss/python/langgraph/streaming)中的公开步骤、正文和结果发到原有 SSE 通道。浏览器不会收到内部图状态或模型内部推理。
- 历史、授权检查、可回看的执行快照与删除流程沿用现有数据库。未启用 LangGraph 的持久检查点。切换表格可继续当前对话，关闭网页、服务重启或进程故障后不会从半途自动重放已执行的工具。
- 受控服务端检查可在内网 `/api/health` 读取 `agent_engine` 和 `agent_graphs`。公网健康检查继续只返回原有公开字段。

## 安装与验收

本机使用项目虚拟环境，执行以下命令。

```powershell
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pip install -r requirements.txt
& $py -m pip check
& $py -B -m pytest -q -p no:cacheprovider tests/test_langgraph.py
& $py -B tests/check_release.py
```

试用站的基础依赖在 `packages/site311`。在兼容的 CPython 3.11 Linux x86_64 环境准备新增依赖，将下载好的 wheel 文件放入发布机 `~/junru-worker/packages/graph-wheels/`。各次发布只读使用这些 wheel 文件。

```sh
python -m pip download --no-deps --only-binary=:all: --require-hashes -r cloud/graph-linux311.txt -d graph-wheels
```

[发布脚本](../cloud/site.py)根据[依赖清单](../cloud/graph-linux311.txt)的摘要创建独立目录。先在无网络容器内核对包摘要、依赖和专项测试，再切换服务。原 `site311` 和前一版本容器的挂载保持不变。切换失败时沿用原有自动回退。

[专项测试](../tests/test_langgraph.py)使用临时 SQLite、模拟店铺和模拟模型，实际执行编译后的图、MCP 与文件生成。测试检查四种聊天入口、只读重试、模型重试、文件去重、取消清理、并发隔离和录单草稿复用。
