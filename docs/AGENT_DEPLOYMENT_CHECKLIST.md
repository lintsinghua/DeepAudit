# DeepAudit v4.0.0 Agent 部署验收清单

## 基础服务与密钥

- [ ] PostgreSQL 15 和 Redis 7 的健康检查通过。生产部署用 `docker compose -f docker-compose.prod.yml ps -a` 查看服务，南京大学镜像版替换为相应清单。
- [ ] `db-migrate` 以状态 0 退出，后端 `/health` 可访问。源码 Compose 在启动 API 的命令中执行 `alembic upgrade head`。
- [ ] 后端与迁移服务读取同一个持久化 `SECRET_KEY`。升级前已备份数据库与上传卷，并核对旧密钥。
- [ ] 首次登录使用 `BOOTSTRAP_ADMIN_EMAIL` 和 `BOOTSTRAP_ADMIN_PASSWORD` 配置的账户。已有部署验证原管理员可以登录。
- [ ] 后端可以访问 Docker 守护进程。该主机有 `deepaudit/sandbox-base:latest` 和任务所需的语言扩展。对于深度模式，已检查 Joern 或有授权的 CodeQL bundle。[镜像与工具检查](SECURITY_TOOLS_SETUP.md)

## 模型、代理与缓存

- [ ] 在「系统配置」验证模型连接。模型 ID、基础 URL、凭据和工具调用能力对应同一路由。OpenRouter 源码部署使用 `OPENROUTER_API_KEY` 或 `LLM_API_KEY`，生产清单可直接传入后者。
- [ ] 经过实际使用的反向代理检查首页与 SPA 路由，例如对 `/index.html` 和 `/agent-audit` 运行 `curl -I`。两者均返回 `Cache-Control: no-cache, no-store, must-revalidate`，带哈希的静态 JS/CSS 有长期缓存。
- [ ] 执行流能持续显示新事件，刷新浏览器后可补读先前记录。代理对 `/api/` 关闭缓冲和缓存。[部署指南](DEPLOYMENT.md)

## 验证任务与检查点恢复

1. 使用一个有权审查的小项目创建标准引擎任务。观察 Baseline，核对预期工具已执行或记录了明确的跳过原因。
2. 等到至少一个切片完成、另有切片待处理时，停止这次验收任务。通过 `GET /api/v1/agent-tasks/{id}/checkpoints` 或工作台确认已有可恢复进度。
3. 在原任务点击 **断点续跑**。核对任务 ID、已完成的切片和之前的发现，观察剩余工作继续推进。旧尝试被成功重跑取代时，执行树显示「已重跑」。活跃耗时排除两次执行之间的等待。
4. 核对最终切片完成数、信号分诊数和费用统计。打开工作台的 Markdown / JSON / HTML 导出，并用已授权请求下载 `report?format=pdf`，确认 PDF 可读取。[用户操作指南](AGENT_AUDIT.md)
