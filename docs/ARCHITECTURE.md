# DeepAudit v4.0.0 系统架构

一次 Agent 审计从项目所有者选择仓库或 ZIP 开始。FastAPI 创建任务，审计引擎建立源码索引并分配切片，PostgreSQL 保存证据、进度和事件。终端工作台可以在任务执行中订阅事件，也可以在任务结束后重新打开同一份记录。

## 组件与数据流

| 组件 | 职责 | 实现入口 |
| :--- | :--- | :--- |
| V3 终端工作台 | React 展示阶段、执行树、切片、SAST 信号、共享黑板和证据链，提供停止、续跑和报告导出 | [工作台](../frontend/src/pages/AgentAudit/)、[任务配置](../frontend/src/components/agent/CreateAgentTaskDialog.tsx) |
| FastAPI 与 SSE | 验证用户及项目归属，创建任务并交给后台 worker。事件带有单调递增的序号，客户端可从最后收到的序号继续订阅 | [任务端点](../backend/app/api/v1/endpoints/agent_tasks.py)、[事件总线](../backend/app/services/audit_engine/runtime/events.py) |
| Audit Engine v2 | 在任务工作区内完成 Baseline、Architect、Parallel Hunt、Critic、Verifier 和 Report。不同角色使用不同的工具集合，读写同一份黑板 | [pipeline.py](../backend/app/services/audit_engine/pipeline.py)、[agents/](../backend/app/services/audit_engine/agents/) |
| LLM 服务 | 解析用户和部署配置，选择适配器。网关按任务预算记录输入、输出、缓存命中和可用的费用数据 | [模型服务](../backend/app/services/llm/)、[调用网关](../backend/app/services/audit_engine/runtime/gateway.py) |
| Docker 沙箱 | 离线运行 SAST、语言服务及相关回归测试。按项目语言和引擎模式选择任务镜像 | [沙箱管理](../backend/app/services/audit_engine/sandbox/)、[镜像构建](../docker/sandbox/) |

产品版本为 **v4.0.0**，新任务在数据库中标记为 `engine_version="v2"`，**V3** 是终端工作台的界面名称。

## 索引、持久化与恢复

- **源代码与索引。** 工作区来自导入的仓库或持久化上传的 ZIP。Layer A 在任务期间建立 SQLite FTS5、符号表和调用图。Layer B 可在沙箱内构建 Joern CPG 或 CodeQL 数据库。
- **任务与事实。** PostgreSQL 的 `agent_tasks` 保存配置、状态和汇总用量，`audit_slices`、`audit_sast_signals`、`audit_blackboard_notes` 和 `agent_findings` 保存审查范围、扫描信号、共享笔记和候选发现。[数据模型](../backend/app/models/agent_task.py)
- **事件与检查点。** `agent_events` 为 SSE 重连提供历史，`agent_tree_nodes` 保存执行树，`agent_checkpoints` 保存恢复状态。持久化层将阶段快照、写操作的黑板差量和节点进度衔接起来。恢复时重建任务所需的临时索引，复用已提交的切片和裁决。[持久化实现](../backend/app/services/audit_engine/persistence.py)
- **部署服务。** Compose 配置 PostgreSQL 和 Redis 的健康检查。FastAPI 启动任务 worker，活动事件通过任务内事件总线发送。历史事件和恢复状态从 PostgreSQL 读取。

## 模块化 Docker 沙箱

标准引擎按语言路由到 `base`、`jvm-go` 或 `native` 镜像。`deep_joern` 和 `deep_codeql` 使用 `deep` 镜像，后者还需在构建时选择 CodeQL bundle。缺少扩展镜像时路由器会提示回退。沙箱不可用时，任务记录警告并继续使用源码索引。评估覆盖率时应同时查看实际执行和跳过的工具。[部署与镜像映射](DEPLOYMENT.md#模块化沙箱镜像)

## 安全边界

- API 按项目归属授权访问任务、事件和报告。自定义模型地址由部署者指定完整基础 URL，云端模型会接收被选入上下文的源码。内网部署可使用 Ollama。[配置说明](CONFIGURATION.md)
- 任务容器禁用网络，以非 root 用户运行，移除 Linux capabilities 并限制内存、CPU 和进程数。源码供读取，临时产物写入 `/work`。仅后端使用 Docker 套接字管理容器。[沙箱实现](../backend/app/services/audit_engine/sandbox/manager.py)
- HardGate 将证据引用与工作区原文做词法匹配，再交给独立角色判断语义。HTML 导出转义不可信内容并过滤 URL 协议，PDF 通过自动转义模板与受限资源加载器生成。[HTML 导出](../frontend/src/pages/AgentAudit/components/ReportExportDialog.tsx)、[PDF 渲染](../backend/app/services/report_generator.py)

## 文档索引

| 读者要做的事 | 文档 |
| :--- | :--- |
| 创建、观察和恢复审计，下载报告 | [Agent 审计用户指南](AGENT_AUDIT.md) |
| 跟踪切片、证据校验、裁决和检查点的实现 | [Agent 引擎架构](AGENT_AUDIT_ARCHITECTURE.md) |
| 部署或升级实例，选择沙箱镜像 | [部署指南](DEPLOYMENT.md)、[部署验收清单](AGENT_DEPLOYMENT_CHECKLIST.md) |
| 设置模型、密钥与任务上限 | [配置说明](CONFIGURATION.md)、[LLM 平台](LLM_PROVIDERS.md) |
| 核对离线工具、语言扩展与深度引擎 | [安全工具配置](SECURITY_TOOLS_SETUP.md) |
| 排查任务状态、费用与基准评测问题 | [常见问题](FAQ.md) |
| 启动后端开发环境和运行测试 | [后端开发指南](../backend/README.md) |
| 查阅旧版论文设计 | [历史设计归档](PAPER_ARCHITECTURE.md) |
