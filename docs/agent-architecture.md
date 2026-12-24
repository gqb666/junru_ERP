# 通用智能体架构改造

## 当前阶段

4.2.0 将 LangGraph 作为 SSE 外壳和安全生命周期，认知决策交给模型。

- `backend/agent_kernel.py` 提供通用 `AgentKernel`、`AgentSessionContext` 和 `ToolRegistry`。
- 工具由注册表描述和调用，业务模块只提供适配器。每次工具调用仍进入原有 `turn.verify`、Evidence、任务日志和输出校验。
- 单据草稿、个人记忆、项目 Shell、脚本和协作工具按成员权限默认可见。模型决定是否调用，工具本身决定参数和副作用。
- Skill 作为方法论和渐进式资料，不再缩小已授权工具或 MCP 范围。
- 知识库模式只作为提示上下文，不再裁剪成员已授权的工具。
- 上下文压缩只改变发给模型的副本。完整会话、工具回执、文件和审计记录保留原文。

## 适配边界

`backend/agent_graph.py` 只负责通用生命周期节点和 SSE 投影。业务模块通过
`graph_adapters.py` 和 `lifecycle.py` 注册为工具或生命周期 Hook，跨店汇总已经移出图文件。
兼容旧 HTTP/SSE 的节点名称只负责调度，不再根据用户文字决定工具。
