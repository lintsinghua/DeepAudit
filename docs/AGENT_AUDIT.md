# DeepAudit v4.0.0 Agent 审计用户指南

## 创建任务与选择范围

1. 在项目管理中导入要审查的 Git 仓库或上传 ZIP。从首页 Agent 审计入口新建任务，选择项目。仓库项目可选择分支。
2. **全仓深扫**保持「目标文件」为空。默认以 `deep` 档位索引项目，将入口、风险代码和 SAST 信号按风险聚合成切片，计划不会因项目较大而按档位截断。
3. **定向深扫**在「目标文件」中每行填写一个相对仓库根目录的文件路径，也可通过可用的文件选择器指定。API 对应 `target_files`。在「排除模式」中每行填写一个模式，例如 `generated/**` 或 `*.min.js`，对应 `exclude_patterns`。显式选择空列表与不指定目标文件均表示全仓。
4. 选择引擎和任务上限后提交。任务创建后会自动开始。文件索引数、计划切片数和实际完成数可分别在工作台查看。

| 引擎 | API 值 | 适用场景 |
| :--- | :--- | :--- |
| Standard | `standard` | 默认。使用 Tree-sitter、调用图、FTS5、按需 LSP 与可用的离线扫描器。 |
| Joern | `deep_joern` | 需要在支持的语言上补充 CPG 数据流路径，使用含 Joern 的深度镜像。 |
| CodeQL | `deep_codeql` | 使用单独许可的 CLI、查询包与 CodeQL 数据库分析。先准备含 CodeQL 的深度镜像。 |

每个任务的 `max_concurrency` 为 1–16，默认 6。`token_budget` 和 `timeout_seconds` 均以 0 表示本项不限。超时单位为秒，模型请求和工具调用另有各自上限。[配置说明](CONFIGURATION.md)、[镜像与工具](SECURITY_TOOLS_SETUP.md)

## V3 经典终端工作台

工作台顶部显示引擎、全仓或定向范围和任务状态。阶段依次为 Baseline、Architect、Parallel Hunt、Critic、Verifier（界面标为 Verify）和 Report。

| 视图 | 操作与读法 |
| :--- | :--- |
| 实时执行流 | 查看带时间的模型、工具和进度事件。选择执行树中的节点可聚焦一个 Agent 的轨迹。浏览器重连会从上次事件序号继续读取。 |
| 执行树 / 切片 | 按角色查看当前工作，或按切片查看优先级、覆盖文件和完成状态。「已重跑」对应 `superseded`，表示这次旧尝试的工作已由后续尝试接手并完成。 |
| 漏洞与证据链 | 跳转到文件和行号，核对证据步骤、Critic 裁决和 Verifier 的确认状态。已确认发现附修复说明与最小 diff。 |
| 攻击面与安全黑板 | 查看入口、防御机制和共享笔记，了解不同角色依据哪些项目事实开展审查。 |
| SAST 信号消化池 | 按信号查看来源、位置和分诊状态。结合切片完成数判断审计是否覆盖了全部计划范围。 |

统计栏显示 Token、Prompt 缓存命中率和可用的预估费用。v2 的活跃耗时累计各次实际执行的时段，中断等待手动恢复的时间单独排除。

## 中断后继续

可恢复的模型或工具执行中断，默认会在相应层级自动重试一次。若任务中断、已停止或仍有待处理的失败切片，打开原任务，检查最后的错误和未完成切片，点击右上角 **断点续跑**。系统在同一任务内从最近检查点恢复，保留已保存的发现和裁决。旧版 v3 创建的 v1 引擎任务只能查看历史。如需重新审计，请为原项目新建任务。

使用 API 的客户端可以通过 `GET /api/v1/agent-tasks/{id}/checkpoints` 查看检查点，向 `POST /api/v1/agent-tasks/{id}/resume` 提交可选的 `checkpoint_id`、新预算或超时。工作台按钮默认使用最近的可恢复进度。

## 导出报告

| 格式 | 获取方式 | 用途 |
| :--- | :--- | :--- |
| Markdown | 工作台「导出报告」选择 Markdown，或请求 `report?format=markdown` | 阅读、编辑或加入代码评审。 |
| JSON | 同一对话框选择 JSON，或请求 `report?format=json` | 机器读取任务元数据和结构化发现。 |
| HTML | 同一对话框选择 HTML 并下载。浏览器从 Markdown 生成独立页面，转义原始 HTML 并过滤危险 URL。 | 分享带样式的报告。 |
| PDF | 使用已授权账户调用 `GET /api/v1/agent-tasks/{id}/report?format=pdf`，后端用 WeasyPrint 返回 PDF 附件。 | 打印或归档。 |

表中的 `report?format=…` 相对路径以 `/api/v1/agent-tasks/{id}/` 为前缀。所有任务 API 复用登录凭据，并检查项目归属。[引擎架构](AGENT_AUDIT_ARCHITECTURE.md)
