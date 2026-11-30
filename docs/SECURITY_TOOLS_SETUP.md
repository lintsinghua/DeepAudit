# DeepAudit v4.0.0 安全工具配置

标准引擎在任务专用的断网 Docker 容器中运行扫描器。后端需要能访问 Docker 守护进程。以下命令从仓库根目录运行，所有镜像应构建在后端实际使用的守护进程中。

## 按语言准备工具

| 工具 | 位置 | 在审计中的用途与条件 |
| :--- | :--- | :--- |
| Semgrep | `base` | 按语言加载镜像内 `/opt/rules/semgrep` 的安全规则，离线生成有源码位置的信号。 |
| Bandit | `base` | 发现 Python 源文件时运行 Python 静态安全检查。 |
| Gitleaks | `base` | 检查工作区中的凭据痕迹，报告中的匹配值会脱敏。 |
| OSV-Scanner | `base` | 对支持的依赖清单或锁文件执行离线检查。需要相应生态的离线漏洞数据库，数据缺失时会记录跳过原因。 |
| ast-grep、ripgrep | `base` | 分别用于语法结构匹配与文本搜索，供 Agent 导航及核对证据。 |
| Gosec（`gosec`） | `jvm-go` | 分析 Go 源码。此扩展同时提供 Java 和 Go 的语言服务。 |
| Cppcheck | `native` | 分析 C/C++，镜像还提供 clangd 和 rust-analyzer。 |
| PHPStan | 通过 `PATH` 检测 | 模块化基础镜像提供 PHP CLI。要启用 PHPStan 检查，需在所选沙箱镜像的 `PATH` 中提供 `phpstan` 可执行文件。 |

```bash
bash docker/sandbox/build.sh base
docker run --rm --network none deepaudit/sandbox-base:latest sh -ec 'semgrep --version && bandit --version && gitleaks version && osv-scanner --version && ast-grep --version && rg --version'
```

Java / Kotlin / Go 项目按需执行 `bash docker/sandbox/build.sh jvm-go`。C / C++ / Rust 项目使用 `bash docker/sandbox/build.sh native`。构建时下载依赖与规则，实际任务使用本地镜像。[镜像路由表](DEPLOYMENT.md#模块化沙箱镜像)、[扫描器实现](../backend/app/services/audit_engine/sast/runner.py)

## 可选的 Layer B 分析

| 任务引擎 | 准备命令 | 能力与许可 |
| :--- | :--- | :--- |
| `deep_joern` | `bash docker/sandbox/build.sh deep` | Joern 在深度镜像内构建 CPG 并查询跨文件数据流，项目采用 Apache-2.0。[Joern 许可证](https://github.com/joernio/joern/blob/master/LICENSE) |
| `deep_codeql` | `bash docker/sandbox/build.sh deep --with-codeql` | 显式加入 CodeQL CLI 和查询包。CLI 使用单独条款，适用于符合条件的开源项目及学术研究，商业私有仓库需相应授权。[CodeQL CLI 条款](https://github.com/github/codeql-cli-binaries/blob/main/LICENSE.md) |

两种深度模式使用同一本地标签 `deepaudit/sandbox-deep:latest`。需要同时使用时，构建带 `--with-codeql` 的版本即可。

## 核对实际覆盖

从有权限的任务读取 `GET /api/v1/agent-tasks/{id}`。响应的 `repo_stats.baseline_sast` 区分 `tools_executed`、`tools_skipped` 和 `errors`。例如，缺少离线数据、没有适用语言或镜像缺少可执行文件时，可在此找到原因。沙箱整体不可用时会有 `skipped_reason`。工作台的 SAST 信号池用于跟踪实际产出的信号及其分诊状态。[Agent 用户指南](AGENT_AUDIT.md)
