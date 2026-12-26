# DeepAudit v4.0.0 常见问题

## 如何选择全仓或定向审计？

创建 Agent 任务时，保持目标文件为空即为全仓深扫。规划器按风险合并相关文件，将识别到的入口、风险代码和 SAST 信号纳入计划。定向审计在 `target_files` 中填写相对仓库根目录的文件路径，用 `exclude_patterns` 排除生成文件等内容。评估覆盖时看实际完成的切片和已分诊信号。[用户指南](AGENT_AUDIT.md#创建任务与选择范围)

## 预算和超时填 0 会怎样？

`token_budget=0` 表示任务 Token 总量不限，`timeout_seconds=0` 表示不设任务执行总时限。并发参数 `max_concurrency` 取 1–16，默认 6。模型请求、工具调用仍有独立的超时及服务端配额。[配置说明](CONFIGURATION.md#每个-agent-任务的参数)

## 自动重试 1/1 后还能继续吗？

可以。可恢复的错误有一次自动重试额度。额度用完后，先按最后的错误检查模型连接、服务配额或沙箱镜像，再在原任务点击 **断点续跑**，复用已提交的切片、证据与评审。服务重启后被标为中断的 v2 任务也可手动恢复。「已重跑」表示历史尝试已有后续尝试完成相应工作。[恢复机制](AGENT_AUDIT_ARCHITECTURE.md#检查点与两级恢复)

## 为什么费用和缓存命中率会随任务变化？

Prompt Cache 复用相同的提示前缀。所选模型、路由、缓存有效期、输入长度和实际命中量都会影响费用。工作台分别统计输入、输出和已缓存 Token。服务商未提供完整计费数据时，费用可能为空。发布样本的观测值是 48.2M tokens、82.8% 缓存命中和约 US$2.44，其他仓库应以各自任务的用量为准。[模型与缓存](LLM_PROVIDERS.md#prompt-caching-与费用)

## 93.0% 的 OWASP 分数如何得到？

从 OWASP BenchmarkJava v1.2 的 2,740 个用例按 Hamilton 最大余数法分层抽取 274 个（10%，`seed=42`），包含 142 个阳性和 132 个阴性。移除标注答案的 XML、`expectedresults-1.2.csv` 与 webapp 提示后，保留完整 `helpers/` 和 `pom.xml`。标准引擎以并发 12 运行完整 Critic 和 Verifier。

最终 TP 132、FN 10、FP 0、TN 132。每类以 TPR − FPR 计算 Youden’s J，11 类的等权平均为 93.0%。用例汇总得到召回率 93.0%、误报率 0.0%、精确率 100.0%、F1 96.4%。8 类满分，其余三类为命令注入 92.3%、弱加密 76.9%、弱哈希 53.8%。完整运行的活跃耗时为 35 分 49 秒。[逐类结果与方法](../README.md#-基准评测表现)

## Standard、Joern、CodeQL 如何选择？

Standard 提供 Tree-sitter 索引、调用图、LSP 和离线 SAST。需要更深的跨文件数据流时选择 `deep_joern` 或 `deep_codeql`。Joern 镜像使用 `bash docker/sandbox/build.sh deep` 构建，Joern 采用 Apache-2.0。CodeQL 需显式使用 `deep --with-codeql` 构建并遵守独立的 CLI 条款。商业私有仓库需具备相应授权。[镜像配置与上游许可](SECURITY_TOOLS_SETUP.md#可选的-layer-b-分析)

## 沙箱降级或扫描器跳过时在哪里查看原因？

检查后端连接的 Docker 守护进程及模块化镜像标签，再查看任务的 `repo_stats.baseline_sast`。它记录实际执行、跳过及出错的工具。例如 OSV-Scanner 需要与依赖生态匹配的离线数据库。SAST 信号数为零时，应结合这些信息判断覆盖范围。[部署验收清单](AGENT_DEPLOYMENT_CHECKLIST.md)

## 怎样打开旧版任务或下载 PDF？

v3 保存的 v1 引擎任务保留为只读历史。需要按新架构重新分析时，为原项目新建 v2 任务。新工作台可下载 Markdown、JSON 和 HTML。PDF 由带登录凭据的 `GET /api/v1/agent-tasks/{id}/report?format=pdf` 生成。[报告导出](AGENT_AUDIT.md#导出报告)

## 如何配置公网 / 局域网 Ollama 或自定义中转站？

默认策略直接放行公网 HTTPS 中转站（执行 DNS/IP 防 SSRF 校验）。对于局域网地址或公网 HTTP 的 Ollama 服务（例如 `http://host.docker.internal:11434/v1` 或 `http://<ip>:11434/v1`），推荐在 `backend/.env` 中设置 `OLLAMA_BASE_URL`，重启后端即可生效，且不会限制其他公网 HTTPS 端点。如需放行多个内网或 HTTP 中转地址，可在 `MODEL_ALLOWED_ENDPOINTS` 中以逗号列出（注意非空列表会进入严格白名单模式；设为 `*` 允许任意公网 HTTP 但仍拦截内网 IP）；如果是在个人单机或受信任的隔离内网环境下高频切换多个本地/内网模型服务，也可显式设置 `ALLOW_PRIVATE_MODEL_ENDPOINTS=true` 并重启后端（请勿用于公网暴露或不可信多用户环境）。[模型与端点配置](CONFIGURATION.md#模型与端点)

## 为什么 ZIP 解压报配额超限？`MAX_FILE_SIZE_BYTES` 起什么作用？

`MAX_FILE_SIZE_BYTES`（默认 200 KB）仅用于传统逐文件扫描模式跳过超大源码文件，不限制 ZIP 解压，也不限制 Agent 深度审计。ZIP 解压防炸弹配额由 `ZIP_MAX_FILE_BYTES`（默认 100 MB）、`ZIP_MAX_EXTRACTED_BYTES`（默认 2 GB）、`ZIP_MAX_ENTRIES`（默认 50000）和 `ZIP_MAX_COMPRESSION_RATIO`（默认 200）控制；解压过程会自动跳过 `.git/`、`node_modules/`、`__MACOSX/` 及超大二进制/编译产物（如 `.jar`、`.pack`、媒体文件等）。若仍触发超限，报错会指明具体文件名和对应配置项，按需排除文件或调大 `ZIP_MAX_*` 即可。[ZIP 解压配额](CONFIGURATION.md#zip-解压配额与扫描文件大小)

## 还有问题？

如需报告使用问题，请附操作系统版本、部署方式、所选引擎、任务状态、脱敏日志与复现步骤。欢迎提交 Issue 或发送邮件至 lintsinghua@qq.com，也可参阅项目的贡献指南。[项目 Issues](https://github.com/lintsinghua/DeepAudit/issues)、[贡献指南](../CONTRIBUTING.md)
