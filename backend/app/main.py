import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import event, func, inspect, or_, select, update

from app.api.v1.api import api_router
from app.core.config import settings
from app.db.init_db import init_db
from app.db.session import AsyncSessionLocal
from app.models.agent_task import AgentTask
from app.models.audit import AuditTask
from app.services.audit_engine.persistence import (
    _running_asyncio_tasks,
    get_task_bus,
    worker_identity,
    worker_presence,
)
from app.services.llm.types import private_endpoints_enabled
from app.services.scanner import record_scan_failure, task_control

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 禁用 uvicorn access log 和 LiteLLM INFO 日志
logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
logging.getLogger("LiteLLM").setLevel(logging.WARNING)
logging.getLogger("litellm").setLevel(logging.WARNING)


async def check_agent_services():
    """检查 Agent 必须服务的可用性"""
    issues = []

    # 检查 Docker/沙箱服务
    try:
        import docker

        client = docker.from_env()
        client.ping()
        logger.info("  - Docker 服务可用")
    except ImportError:
        issues.append("Docker Python 库未安装 (pip install docker)")
    except Exception as e:
        issues.append(f"Docker 服务不可用: {e}")

    # 检查 Redis 连接（可选警告）
    try:
        import os

        import redis

        redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
        r = redis.from_url(redis_url, password=os.environ.get("REDIS_PASSWORD") or None)
        r.ping()
        logger.info("  - Redis 服务可用")
    except ImportError:
        logger.warning("  - Redis Python 库未安装，部分功能可能受限")
    except Exception as e:
        logger.warning(f"  - Redis 服务连接失败: {e}")

    return issues


def _scan_config(task):
    try:
        config = json.loads(task.scan_config or "{}")
    except (ValueError, TypeError):
        return {}
    return config if isinstance(config, dict) else {}


@event.listens_for(AuditTask, "before_update")
def _record_legacy_worker(mapper, connection, task):
    # Both legacy scan entry points register locally before committing RUNNING.
    if (
        task.status == "running"
        and inspect(task).attrs.status.history.has_changes()
        and task_control.is_active(task.id)
    ):
        task.scan_config = json.dumps(
            {**_scan_config(task), **worker_identity()}, ensure_ascii=False
        )


async def recover_interrupted_v2_tasks(db, *, first_worker=True):
    now = datetime.now(UTC)
    # BackgroundTasks starts after the create response commits.
    cutoff = now - timedelta(minutes=5)
    live = {}

    async def owner_alive(plan):
        owner = plan.get("worker_instance")
        if type(owner) is not int or not 0 <= owner < 2**63:
            return False
        if owner not in live:
            if db.get_bind().dialect.name == "postgresql":
                live[owner] = not await db.scalar(select(func.pg_try_advisory_xact_lock(owner)))
            else:
                pid = plan.get("worker_pid")
                live[owner] = False
                if type(pid) is int and 0 < pid < 2**31 and pid != os.getpid():
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        pass
                    except PermissionError:
                        live[owner] = True
                    else:
                        live[owner] = True
        return live[owner]

    for model in (AgentTask, AuditTask):
        query = select(model).where(
            or_(
                model.status == "running", (model.status == "pending") & (model.created_at < cutoff)
            )
        )
        if model is AgentTask:
            query = query.where(AgentTask.engine_version == "v2")
        for task in await db.scalars(query.with_for_update(skip_locked=True)):
            match = [model.id == task.id, model.status == task.status]
            values = {"status": "failed", "completed_at": now}
            if model is AgentTask:
                worker = _running_asyncio_tasks.get(task.id)
                plan = task.audit_plan or {}
                if (
                    (worker and not worker.done())
                    or get_task_bus(task.id)
                    or await owner_alive(plan)
                ):
                    continue
                match.append(AgentTask.audit_plan["run_id"].as_string() == plan.get("run_id"))
                values["error_message"] = "服务重启导致任务中断，可点击断点续跑从最近检查点恢复"
            else:
                plan = _scan_config(task)
                if task_control.is_active(task.id):
                    continue
                if task.status == "running":
                    if await owner_alive(plan):
                        continue
                    # Pre-ownership rows cannot be attributed during a rolling restart.
                    if not plan.get("worker_instance") and (
                        not first_worker
                        or (task.started_at and task.started_at.replace(tzinfo=UTC) >= cutoff)
                    ):
                        continue
                match.append(AuditTask.started_at == task.started_at)
                record_scan_failure(task, "服务重启导致扫描中断")
                values["scan_config"] = task.scan_config
                db.expunge(task)
            await db.execute(update(model).where(*match).values(**values))
    await db.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    应用生命周期管理
    启动时检查旧版演示凭据并初始化系统模板
    """
    logger.info("DeepAudit 后端服务启动中...")

    # 先完成凭据升级，再开始接受请求。
    async with AsyncSessionLocal() as db, worker_presence(db) as first_worker:
        await init_db(db)
        await recover_interrupted_v2_tasks(db, first_worker=first_worker)
        await _log_startup_services()
        yield

    logger.info("DeepAudit 后端服务已关闭")


async def _log_startup_services():
    # 检查 Agent 服务
    logger.info("检查 Agent 核心服务...")
    issues = await check_agent_services()
    if issues:
        logger.warning("=" * 50)
        logger.warning("Agent 服务检查发现问题:")
        for issue in issues:
            logger.warning(f"  - {issue}")
        logger.warning("部分功能可能不可用，请检查配置")
        logger.warning("=" * 50)
    else:
        logger.info("  - Agent 核心服务检查通过")

    if private_endpoints_enabled():
        logger.warning("=" * 50)
        logger.warning(
            "安全提示: 已开启 ALLOW_PRIVATE_MODEL_ENDPOINTS=true，自定义模型端点将放行本机/内网及 HTTP 地址。"
        )
        logger.warning(
            "该模式仅适用于个人单机或受信任的隔离环境，请勿暴露到公网或不可信多用户环境。"
        )
        if settings.PUBLIC_REGISTRATION_ENABLED:
            logger.warning(
                "检测到 PUBLIC_REGISTRATION_ENABLED=true，建议同时设为 false 以防止未授权用户注册访问内网端点。"
            )
        logger.warning("=" * 50)

    logger.info("=" * 50)
    logger.info("DeepAudit 后端服务已启动")
    logger.info("API 文档: http://localhost:8000/docs")
    logger.info("=" * 50)


app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan,
)

# Configure CORS - Allow all origins in development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, replace with specific frontend URL
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count", "Content-Disposition"],
)

app.include_router(api_router, prefix=settings.API_V1_STR)


@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.get("/")
async def root():
    return {
        "message": "Welcome to DeepAudit API",
        "docs": "/docs",
    }
