# 君如协同 3.0.3 交接说明

## 试用环境

本机网页监听 127.0.0.1 的 17320 端口，使用单独的 MySQL 测试库。私有云试用站通过 Netcatty 本地转发访问 17321 端口，有独立的 MySQL 试用库。两个工作区均使用模拟数据，各自配置成员与模型。仅发布脱敏源码、测试和部署文件。个人文件、数据库连接、第三方脚本和服务凭据保留在各自运行环境。

## 业务口径

| 问题 | 采用的口径 | 代码与验收 |
| --- | --- | --- |
| 同一客户再次咨询 | 保留重复记录，统计有效询盘时只认首询。待核和无效单列。线下建档不产生询盘 | `backend/trading.py` |
| 运营是否再录一次 | 通过审核的销售合同直接进入已审合同。历史群报单作补充，不再计销售 | `backend/matching.py`、`backend/deals.py` |
| 哪个月算业绩 | 按合同签订月计入已审合同。合同调整按生效月分到各产品，历史月份的签约额保留 | `backend/reports.py`、`backend/grids.py` |
| 哪个月算回款 | 收款和退款各按实际到账日。后补合同分配按原流水归属月。月末余额等于期初加当月未分配净额 | `backend/finance.py`、`backend/reports.py` |
| 同月询盘转化 | 以当月有效首询为分母，按同月签约且已审核的关联首询去重。复购和跨月签约仍按签约月计销售。按周查看时客户归属获取周 | `backend/operations.py` |
| 平台费用与 ROI | 广告消耗加平台基础费，减各店对应的广告减免和平台减免。预估毛利除以减免后费用得到总 ROI。若费用缺失、减免超本店消耗、分母为零或缺利润率，相关比值留空 | `backend/operations.py` |
| 线上运营分析 | 以可见的询盘、已审合同、当月调整、广告和计划为基础。平台报告的广告询盘量与去重有效询盘分别显示。费用按店铺核对，未设置个人分摊公式 | `web/src/Operations.tsx` |

## 工具与授权

[工具目录](../contracts/mcp-tools.json)及 [OpenAPI](../contracts/agent-openapi.json)由 `python -B -m agent.toolkit` 生成。角色和表范围在 `backend/permissions.py`，助手分配在 `backend/ai_access.py`，令牌校验在 `backend/gateway.py`。工具的写入提示单独受客户端 `--read-only` 限制。

| 默认角色 | 默认查询令牌 | 角色允许的全部工具上限 |
| --- | ---: | ---: |
| 负责人 | 40 | 97 |
| 运营 | 17 | 71 |
| 销售 | 20 | 28 |
| 销售组长 | 21 | 30 |
| 财务 | 6 | 12 |
| 管理层 | 34 | 86 |
| 系统管理员 | 0 | 0 |

以上基于空白工作区的默认策略。自定义角色与个人例外会改变目录。工具可见不代表商家账户已授权、模型已配置或云端执行器在线。

- `sales_details` 仅返回筛选客户的明细。客户同名时先用 `find_subjects` 核对。
- `product_analysis` 单列签约净额、当月调整和当月业绩。即使本月没有新合同，也保留生效的产品调整。
- `cash_summary` 查看期间收退款，`cash_balance` 核对期初、本月、月末及当前待分配额，`list_cash_pool` 逐笔核对跨月余额。未分配款项没有合同归属。
- `online_gaps` 查看待补资料，`online_store_roi` 核对分店投入产出。跨店合计不以一个店铺的减免抵扣其他店铺的消耗。
- 文件工具生成独立副本。授权上下文变化后需重新核验文件可见性。角色权限和令牌不会允许业务聊天直接审批或付款。

## 在隔离环境重跑验收

使用已装依赖的 Python 和编译后的前端。浏览器测试需要本机 Chrome、Playwright 与空闲的 17366 端口。截图参数应指向新的空目录。

```powershell
$py = Join-Path $env:LOCALAPPDATA 'Junru/Workspace/runtime28/Scripts/python.exe'
& $py -B -m pytest -q
& $py -B tests/ui_flow.py --roles --screenshots ../qa-roles
& $py -B tests/ui_flow.py --workbench --screenshots ../qa-ops
& $py -B tests/acceptance_report.py --roles ../qa-roles --workbench ../qa-ops --dest ../qa-report
```

`tests/test_reconciliation.py` 复现跨月调减、退款、费用不全、多店归属、多人权限和同客多单。浏览器测试使用独立 SQLite、模拟数据和受控回复。MCP 端到端测试通过 stdio 启动独立进程，访问隔离的 HTTP 网关。连接正式店铺后仍需核对真实账户与数据范围。

## 发布与回退

私有仓库按提交号发布。服务器取回短时有效的源码归档，再按文件清单检查内容。已验证的发布目录由 `cloud/site.py` 启动。脚本先检查已安装组件与离线命令，再构建网页，启动受限试用容器，验证回环站点、导出和隔离运行。应用健康检查失败时恢复之前的容器。已有 MySQL 卷保持独立。

本机授权失效时使用「重新连接云端.cmd」，由操作者在本机填写新的 Netcatty HTTP 配置。验证指定主机成功才替换受保护的连接文件。模型密钥、授权值和临时下载地址均不写入仓库。
