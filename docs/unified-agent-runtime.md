# 统一智能体运行时（特性分支阶段一）

分支：`feat/unified-agent-runtime`。目标架构参考 DSH、opencode、pi-agent：模型只面对一个工具目录和一个技能目录，模型自主选择下一步；注册、校验、权限、审批、执行和回执由统一运行时负责。

## 已完成的第一阶段

### 1. 统一工具目录

新增 `backend/tool_registry.py`，将以下来源的当前轮可用工具编译成同一个 `ToolCatalog`：

- `agent.toolkit.TOOLS` 的静态业务／平台／文件工具；
- `agent_runtime`、`extension_tools`、`office_tools`、`developer` 等运行时能力；
- `shop_batch_data`、`read_saved_table` 等协调器；
- 外部 MCP 工具。

`ToolDescriptor` 现带有来源、分组、`mutating`、`approval` 和标签。`AgentKernel.ToolRegistry` 的 `ToolSpec` 保存这些元数据；`search_capabilities` 和模型工具广告从同一个目录取数，不再各自拼装。

兼容性说明：执行分支和旧权限名单仍由现有适配器承载。这是把“模型看到的目录”收敛为唯一来源的第一步，不等于旧分支已经删除。

### 2. 统一技能目录

新增 `backend/skill_registry.py`：

- 业务 Playbooks、1688 指南、hub 技能和个人技能通过一个逻辑目录搜索；
- 同 id 的技能只返回一张卡片，hub 是可执行技能的 canonical 来源；
- `load_skill` 现在也能加载个人技能正文，旧的 `read_skill_file` 继续保留为兼容入口；
- 业务聊天和 1688 智能体的 `search_skills` / `load_skill` 都转到同一套解析与加载逻辑；
- 技能卡片新增 `name`、`source`、`channel`、`load_with`，输出 schema 已同步扩展。

### 3. 关闭员工创建智能体

- 后端 `agent_space.save`：非管理员新建 `kind=agent` 返回 403；已有智能体的编辑和停用不受影响。
- 前端“我的智能体”隐藏非管理员的新建按钮。

### 4. 可显式开启的全权策略（默认关闭）

新增管理员接口 `GET/POST /api/work/agent-policy`，请求体 `{"full_access": true}`。
开启后，所有启用账号的默认助手会获得全部已注册工具、全部表编辑级别和合并后的
1688／业务工具集合，包括 `run_cli`、`run_cli` 的联网开关、`project_shell`
和全部平台目录工具。此开关默认关闭，不会因部署分支而自动改变现有权限。

开启全权策略仍不会自动把 shell 命令改成另一套沙箱：真正执行仍由现有隔离计算节点完成。

## 尚未完成、需要在后续提交处理的事项

以下内容没有在阶段一中宣称完成：

1. **单一聊天入口**：`chat` 与 `agent1688` 仍是两套历史 kind 和前端路由。工具和技能目录已经合并，但还没有迁移会话历史到单一默认智能体。
2. **全环境放开**：虽然全权策略已开放全部工具及项目 Shell 的联网入口，但命令本身仍在隔离计算节点执行；还没有改成宿主级任意命令执行器。
4. **按角色配置默认／员工智能体可见性**：现有全局智能体已有 `roles` 字段；新的统一默认智能体还没有对应的可见性配置面板。
5. **执行层完全去 if/elif**：`agent_runtime.run`、`Turn.resolve_sync/execute_sync` 仍有业务分支，需要按工具族逐批迁移到注册 handler。
6. **所有旧测试适配新权限策略**：历史测试中仍有员工创建智能体的场景，需按“管理员创建、员工使用”的新规则改写。

## 设计约束

- 模型选择工具的自由度不应来自绕过授权；统一目录只负责声明和呈现，权限与审批应在执行前由同一条中间件链完成。
- 新工具未声明行为时按有副作用并需要确认处理，不能因为漏改某个名单而被当作只读。
- Skill 应由同一份清单描述正文、参考文件、脚本入口、依赖工具、凭据、网络和副作用；当前阶段只统一了发现和加载入口，清单治理仍在后续。
