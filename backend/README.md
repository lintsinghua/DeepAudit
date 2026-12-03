# DeepAudit v4.0.3 backend

FastAPI serves the project API, audit task journal and event stream. PostgreSQL stores users, projects, findings and checkpoints. Each new Agent task runs through `app/services/audit_engine/` with `engine_version="v2"`.

## Run from source

Use Python 3.11+, uv, PostgreSQL 15 and Redis. The commands below start the database and Redis locally through Docker Compose. A Docker daemon with the modular sandbox images enables offline scanners and regression tests. [Sandbox setup](../docs/SECURITY_TOOLS_SETUP.md)

1. From the repository root, initialize a **new** development environment.

   ```bash
   cp backend/env.example backend/.env
   openssl rand -hex 32
   ```

   Save the generated value as `SECRET_KEY` in `backend/.env`. Set `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD` and the LLM provider, model and credentials. For an existing installation, use its saved key. [Configuration](../docs/CONFIGURATION.md)

2. Start the dependencies, prepare the standard sandbox image and migrate the local database.

   ```bash
   docker compose up -d db redis
   bash docker/sandbox/build.sh base
   cd backend
   uv sync
   uv run alembic upgrade head
   ```

3. Start the API from `backend/`.

   ```bash
   uv run uvicorn app.main:app --reload
   ```

   The API listens on port 8000. [Health check](http://localhost:8000/health) / [OpenAPI documentation](http://localhost:8000/docs)

## Run the engine and security regression tests

From `backend/`, use the locked development dependencies installed by `uv sync`. Local PDF rendering requires WeasyPrint’s native Pango libraries, which the backend Docker image installs.

```bash
LLM_MAX_TOKENS=4096 uv run pytest tests/audit_engine/ tests/test_security_regressions.py -q
```

## Follow a task through the codebase

| Path under `app/` | Responsibility |
| :--- | :--- |
| `api/v1/endpoints/agent_tasks.py` | Authorize project access, create or resume tasks, serve SSE and export reports. |
| `services/audit_engine/pipeline.py`, `agents/` | Define the pipeline contract, coalesce slices and schedule six phases. |
| `services/audit_engine/intelligence/`, `sast/`, `sandbox/` | Build the source index, normalize offline scanner signals and select isolated task containers. |
| `services/audit_engine/tools/`, `runtime/`, `blackboard/` | Scope tools by role, meter model calls, validate citations and share evidence. |
| `services/audit_engine/persistence.py`, `models/agent_task.py` | Commit checkpoints, replay progress and expose durable results. |
| `services/llm/` | Select provider adapters and manage model parameters, prompt caching and usage. |

[System architecture](../docs/ARCHITECTURE.md) / [Engine internals](../docs/AGENT_AUDIT_ARCHITECTURE.md)
