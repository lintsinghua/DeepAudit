# DeepAudit v4.0.0 Agent 审计引擎

`backend/app/services/audit_engine/` 是生产审计引擎。它的数据库标识是 `v2`。`pipeline.py` 定义输入、覆盖率和结果契约，`run_standalone_audit` 可脱离数据库运行。API worker 在 `persistence.py` 中接入数据库、事件流和检查点。[引擎入口](../backend/app/services/audit_engine/pipeline.py)

## 两层代码智能

| 层 | 数据与取得方式 | 实现 |
| :--- | :--- | :--- |
| Layer A（标准） | Tree-sitter 按审计范围解析源文件。SQLite 保存文件、符号、导入、调用边和 FTS5 索引。按需 LSP 提供定义与引用导航，沙箱内的 ripgrep 和 ast-grep 提供文本及结构化搜索 | [indexer.py](../backend/app/services/audit_engine/intelligence/indexer.py)、[service.py](../backend/app/services/audit_engine/intelligence/service.py)、[lsp_bridge.py](../backend/app/services/audit_engine/intelligence/lsp_bridge.py) |
| Layer B（可选） | `deep_joern` 构建代码属性图，`deep_codeql` 构建 CodeQL 数据库。后端将定位到源码的路径归一化为信号，可结合 Architect 给出的项目污点规范补充分析。构建失败会记录诊断，Layer A 仍可使用 | [Layer B 接口与实现](../backend/app/services/audit_engine/intelligence/backends/) |

## 六阶段调度

| 阶段 | 决策与交付物 |
| :--- | :--- |
| 1. Baseline | 建立 CodeIndex、选择沙箱并运行适用的离线 SAST。记录实际执行、跳过和报错的工具，将结果归一化为有位置和稳定标识的信号。 |
| 2. Architect | 标注外部入口、鉴权与校验机制，提交项目的 source、sink、sanitizer 规范，并提出优先审查的调用链。 |
| 3. Parallel Hunt | `RiskWeightedSlicer` 结合 Architect 建议、入口、风险函数和 SAST 信号，按模块、风险和容量合并切片。默认不按审计档位截断。显式选中的索引文件即使没有信号也会排入计划。Hunter 并行分诊，可用自定义规则查找同类变体。 |
| 4. Critic | 用新的上下文检查通过 HardGate 的候选，判断误报、重复项及严重性。同文件候选串行，各文件组可并行。后续评审能看到先前裁决，避免两个评审互相判重。 |
| 5. Verifier | 独立检查 Critic 接受或降级的发现。Tier B 运行针对真实模块的现有防御性回归测试，Tier C 回到源码逐步核对，必要时沿调用关系跨文件取证。确认时提交修复说明与最小修复 diff，证据不足时记录未能确认。 |
| 6. Report | 汇总安全评分、切片完成度、信号分诊、用量与费用。工作台及 API 提供 Markdown、JSON、HTML 和 PDF。 |

切片计划覆盖范围内所有已识别的安全相关文件与扫描信号。预算、超时和工具可用性会影响实际完成情况，报告分别列出计划与完成数。[编排器](../backend/app/services/audit_engine/agents/orchestrator.py)、[切片规划](../backend/app/services/audit_engine/agents/slicer.py)

## 工具、证据与共享黑板

- **角色与工具。** 运行时按角色注册工具及参数 schema，再将可写操作限制在已分配的切片或发现。Hunter 用 `submit_candidate_finding` 提交候选，用 `complete_slice` 提交分诊结果。Verifier 可执行相关沙箱测试。[角色注册](../backend/app/services/audit_engine/tools/registry.py)、[任务级约束](../backend/app/services/audit_engine/agents/assignments.py)
- **HardGate。** 候选必须引用工作区内的文件与有效行号。校验器核对代码片段、符号和主位置的证据覆盖，并返回具体的不匹配项。通过词法校验后，候选仍需接受语义复核和独立验证。[hard_gate.py](../backend/app/services/audit_engine/blackboard/hard_gate.py)
- **Shared Blackboard。** 入口、防御机制、污点规范、信号、切片和候选共享一份状态。候选按归一化的漏洞类型、文件和符号生成指纹，无符号时用行区间定位。重复提交合并到同一候选，保留更充分的证据。[store.py](../backend/app/services/audit_engine/blackboard/store.py)

## 检查点与两级恢复

阶段、切片和评审边界形成编排器快照。子智能体保存迭代、工具调用及写入进度，写操作的 `blackboard_delta` 只携带本次变化。持久化层持有任务行锁，按智能体原位更新实时检查点，按评审名称原位更新复核检查点。完成的节点压缩为摘要，减少长任务反复存储上下文的开销。

1. **自动恢复。** 子智能体从自己的检查点重试可恢复错误，默认最多一次。任务 worker 遇到可恢复的执行异常也有一次自动重试额度，从最近持久化状态接手。预算耗尽和主动取消有各自的终止状态。
2. **手动恢复。** 用户点击「断点续跑」后，worker 读取编排器快照并重放后续差量，结合节点、剩余切片、评审裁决与用量恢复。已提交的工作会被保留，成功重跑所取代的旧尝试标记为 `superseded`。恢复期间使用同一任务 ID。

活动事件可通过 SSE 接收，断线后按 `after_sequence` 补读 PostgreSQL 的事件记录。服务重启时会识别已失去 worker 的 v2 任务，并使其可从工作台手动恢复。[持久化与恢复](../backend/app/services/audit_engine/persistence.py)、[任务端点](../backend/app/api/v1/endpoints/agent_tasks.py)

## 执行隔离

后台通过 Docker 守护进程为任务选择镜像并创建独立容器。源码以只读子目录挂载或复制为受保护的工作副本。非 root 进程在断网容器中读取 `/workspace`，临时文件写入 `/work`。容器受 CPU、内存及 PID 限制，任务结束后释放。[沙箱管理](../backend/app/services/audit_engine/sandbox/manager.py)、[镜像与离线工具](SECURITY_TOOLS_SETUP.md)
