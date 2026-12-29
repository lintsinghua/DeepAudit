# Changelog

All notable changes to this project will be documented in this file.

## [4.0.7] - 2026-12-29

### Security

- Hardened custom model relay SSRF protection by rejecting LiteLLM internal routing prefixes (`responses/`, `speech/`, including provider-prefixed forms) in `validate_model_name` and `LiteLLMAdapter._validate_request_config`, detecting unprefixed `responses`-mode models (e.g., `o3-pro`), and installing a `ContextVar`-scoped `AsyncHTTPHandler` / `HTTPHandler` guard that forces all LiteLLM outbound requests through the origin-pinned, DNS-validated, no-redirect HTTP client (`GHSA-q75g-x9r3-hc5q`, #295).
- Hardened exported HTML and Markdown audit reports against script injection by escaping raw-state `marked` text tokens alongside `html`/`link`/`image`, post-sanitizing rendered HTML with a strict browser-native `DOMParser` allowlist, rejecting protocol-relative URLs and `mailto:` images, injecting a strict `Content-Security-Policy` `<meta>` tag in exported HTML reports, and using dynamic-length backtick code fences with collapsed headings in backend Agent Markdown reports (`GHSA-5724-mcfq-f6rg`, #295).
- Enforced ownership and system visibility checks (`is_system == True` or `created_by == user_id`, fail-closed when `user_id` is omitted) when loading `PromptTemplate` and `AuditRuleSet` records in `LLMService.prepare_code_analysis` / `analyze_code_with_rules` across instant, repository, and ZIP scans, and prevented promoting another user's private prompt template to default (`GHSA-5gq5-9frw-jgr5`, #295).
- Bound `source_target` and triggering actor identity (`triggered_by`) across Agent task create, start, resume, and worker execution so repository/source drift fails with `409 Conflict` (including on automatic retries and regular project repository scans), loaded worker Git/LLM credentials from the triggering actor rather than `task.created_by`, and stripped spoofable runtime keys from imported `AgentTask.audit_plan` payloads (`GHSA-48cr-q44v-2pr8`, #295).

## [4.0.6] - 2026-12-29

### Added

- Opt-in `ALLOW_PRIVATE_MODEL_ENDPOINTS` environment variable (default `false`) for single-user local or trusted isolated intranet deployments with startup security warnings, while preserving URL validation, redirect blocking, official-host path guards, and operator API key isolation (#287, #288).
- Upgraded the default system audit rule set to **OWASP Top 10 (2025)** with updated A01–A10 categories, prompts, remediation suggestions, and official `https://top10.owasp.org/2025/` links, while smoothly migrating legacy `OWASP Top 10` in place to `OWASP Top 10 (2021)` with its original UUID intact for historical task compatibility (#283, #292).
- Optional `default_triage_status` bulk signal triage (`false_positive` / `duplicate` / `skipped`) on `complete_slice` so Hunter agents can triage large slices without enumerating dozens of 64-character signal hashes (#281, #291).

### Fixed

- Safely skip ZIP symlinks and special files (FIFOs, devices, sockets) during archive validation and extraction after path-safety, duplicate-path, encryption, and raw-entry DoS checks, reject empty collapsed ZIP workspaces, and filter symlinks/special files out of ZIP project file tree previews (`GET /api/v1/projects/{id}/files`) (#282, #289, #293).
- Split oversized Architect-proposed slices via `_chunks()` to enforce `MAX_SIGNALS_PER_SLICE` and `FILES_PER_SLICE`, and distinguish first-token vs. inter-chunk stream timeouts with stage and threshold diagnostics in `LiteLLMAdapter` (#281, #291).
- Added Docker Compose backend healthchecks (`condition: service_healthy`), empty `BOOTSTRAP_ADMIN_*` `.env` normalization, frontend backend-offline detection (`502/503/504`) and FastAPI 422 error parsing, structured `/api/v1/config/test-llm` `EndpointPolicyError` diagnostics, and improved ZIP extraction quotas (100 MB per-file default, >1 MB compression-ratio floor, skipping ignored directories and oversized binary artifacts) (#284, #285, #286).
- Expanded `.gitattributes` to enforce LF line endings across all `*.sh` scripts and added build-time `\r` stripping on `docker-entrypoint.sh` in both `frontend/Dockerfile` and `backend/Dockerfile` to prevent Windows CRLF startup failures (#257, #290, #293).

## [4.0.5] - 2026-12-19

### Added

- Reusable multi-arch (`linux/amd64`, `linux/arm64`) sandbox extension publishing workflow (`.github/workflows/sandbox-extensions.yml`) wired into both `Release` and `Docker Publish`, publishing `jvm-go`, `native`, and `deep` (Joern without CodeQL) images pinned to each run's base sandbox digest with post-push manifest verification (#275, #277).

### Fixed

- Resolved pre-pulled sandbox extension images matching the configured `SANDBOX_IMAGE` registry (including mirrors) and tag (`<profile>-<tag>`) after checking local tags in `SandboxImageRouter`, wired `selection.image` through `AuditOrchestrator`, and improved missing-extension hints and deployment docs (#275, #277).
- Localized audit report previews and exports (Agent Markdown/PDF, file-by-file scan Markdown/PDF, and instant analysis PDF) to follow the active frontend UI language via a `locale` query parameter (`zh` / `en`, defaulting to Chinese) while preserving original findings, AI analysis text, and JSON structure (#276, #278).

## [4.0.4] - 2026-12-15

### Added

- Unified single-source-of-truth RBAC module (`backend/app/core/permissions.py`) using `users.role == "admin"` for authorization while keeping `is_superuser` strictly synchronized, plus fail-closed startup role reconciliation (`reconcile_user_roles`) (#270, #271).
- Admin-only User Management page (`/admin`) with user listing, search, role/status filters, pagination, user creation, profile/role editing, password reset, enable/disable toggle, and safe user deletion with `409` conflict protection and optional `reassign_to` project/task ownership transfer (#270, #271).
- Dedicated Personal Settings route (`/settings`) separating per-user LLM/repository/SSH configuration and personal data management from admin-only `/admin` (hidden in sidebar for non-admins and guarded by `AdminRoute`) (#270, #271).
- Project Member Management tab (`ProjectMembersTab`) and member candidate lookup (`GET /api/v1/projects/{id}/member-candidates`, email/user_id add support) with full `ProjectMember.role` enforcement (`viewer`, `member`, project `admin`, `owner`, `system_admin`) across projects, tasks, scans, Agent tasks, background workers, and permission-aware UI views (#270, #271).

### Changed

- Removed deprecated legacy `supabase/migrations/full_schema.sql` directory and outdated Supabase documentation references in `SECURITY.md` and `DISCLAIMER.md` (#267, #268).
- Restricted server-wide `DELETE /api/v1/ssh-keys/known-hosts` to system administrators, aligned admin authorization errors to HTTP `403`, and added immediate JWT `token_version` revocation when disabling or demoting a user (#270, #271).
- Removed dead `LogCategory.PERFORMANCE` enum and unreachable non-`'api'` `dbMode` branches in frontend `Dashboard` and `DatabaseManager` (#266).

### Fixed

- Restored dynamic Tier A/B sandbox verification (`sandbox_exec` and `sandbox_http`) for the Verifier agent while preserving static-only fallback, isolation guards, and checkpoint-resume recovery (#266).
- Preserved `AuditSlice`, `AuditSastSignal`, `AgentFinding.slice_id`/`signal_id`, and `AuditSastSignal.linked_finding_id` relationships across v2 backup export/clear/restore (#266).
- Drained buffered Docker exec pre-read bytes after HTTP 101 Upgrade and separated bounded attach deadlines from command timeouts in the sandbox client (#266).
- Fixed inactive `TabsContent` panels retaining layout spacing in `ProjectDetail` and `Settings` when styled with `flex` (#271).

## [4.0.3] - 2026-12-03

### Added

- Native Bitbucket repository support with workspace/project/repository token or `username:password` Basic credentials (`BITBUCKET_TOKEN`, `BITBUCKET_ORIGIN`), branch listing, cloning, and system configuration UI (#38).
- Native Gitblit repository support with HTTP Basic or federation token authentication (`GITBLIT_TOKEN`, `GITBLIT_ORIGIN`), `/r/` and `/git/` repository URL parsing, and branch enumeration via `info/refs` (#209).
- Markdown report export for file-by-file scan tasks alongside JSON and PDF exports (#169).
- Multi-criteria filtering (search, severity, issue/vulnerability type, triage status) and expanded triage statuses (`confirmed`, `suspicious` / `needs_review`) across Task Detail, Project Issues, and Agent Findings (#77).
- Streaming Agent activity log export (`GET /api/v1/agent-tasks/{task_id}/events/export`) in JSON and Markdown formats with optional sub-agent filtering and automatic credential redaction (#224).
- Optional `SCAN_EXTRA_EXTENSIONS` setting for custom file extensions (#102) and optional `LLM_TOP_P` setting that remains omitted when unset (#212).
- GitHub Actions `Backend Ruff` workflow and `scripts/check_ruff.py` enforcing Ruff lint and formatting on changed backend files (#86).

### Fixed

- Restore earlier Agent activity logs beyond the live buffer window via incremental history loading and show full unclipped payload details on log entry expansion (#162).
- Scan and deterministically index MyBatis XML mappers to surface dynamic `${...}` SQL injection paths (#70).
- Centralize backend scannable file extensions and include `.vue` single-file components in scanning and indexing (#102).
- Enforce `LLM_CONCURRENCY` limits and `LLM_GAP_MS` request pacing consistently during file-by-file scans (#192).
- Omit unset `top_p` from LLM requests so strict providers such as Moonshot Kimi K2.5 do not reject requests (#212).
- Support server-side pagination and search beyond the first 100 projects in the Projects view (#186).
- Prevent React DOM reconciliation crashes (`removeChild` / `insertBefore`) when browser translation extensions relocate text nodes (#216, #219).
- Make sidebar navigation independently scrollable on short viewports so lower menu items remain reachable (#207).

### Docs

- Updated `CVEList.md` and multilingual READMEs with 6 OpenClaw CVE IDs and VulnCheck CVSS v3.1 base scores (55 CVEs across 17 projects).

## [4.0.2] - 2026-12-03

### Fixed

- Prevent the source indexer from raising `IndexError: child index out of range` when a Tree-sitter node has no named children, allowing baseline audits to continue (#265).

## [4.0.1] - 2026-12-01

### Added

- Overhauled LLM provider chain supporting 20 mainstream providers and OpenAI-compatible custom relays, with isolated per-provider draft configuration and unified model catalog discovery (#261).
- Complete EN/ZH bilingual frontend internationalization with 1,344 aligned keys across all namespaces, language toggle, and synchronized English-default / Chinese / Japanese READMEs (#261).
- JWT `token_version` revocation (`012_add_user_token_version`) invalidating active tokens on password change or forced sign-out, login rate limiting, `MultiFernet` credential key rotation, and v2 backup/restore round-trip verification (#264).
- Composite event sequence index (`011_add_agent_events_seq_index`) and `runtime-config.json` frontend runtime configuration (#264).

### Changed

- Default `docker-compose.yml` binds PostgreSQL and Redis ports to `127.0.0.1` instead of `0.0.0.0` (#262).
- Removed 58 dead frontend modules, 34 unused frontend packages, dead backend RAG/ChromaDB remnants, and obsolete setup scripts; compressed `DeepAudit.gif` by 79% (47 MiB to 10 MiB) and aligned sandbox image tags (#263).

### Fixed

- Fail fast on fatal LLM HTTP 401/402 auth/quota errors during Agent audits and surface upstream error messages directly in `/api/v1/config/test-llm` (#264).
- Hardened Git/SSH SSRF validation, unified DNS deadline, project/ZIP ownership authorization, streaming upload size caps, per-task LLM adapter isolation, SSE DB session release, Baidu query credential scrubbing, and frontend auth log / report export redaction (#262).
- Fixed Dark/Light UI regressions across the app: uncompiled `dark:cyber-bg-elevated/90` white terminal footer, dynamic terminal version and ZIP/REPO taskType derivation, Dashboard Recharts donut/line clipping and dark tooltip contrast, theme-aware bottom-right Sonner toasts, Create Project sticky dialog footer, Prompt card `line-clamp` slicing, light-mode contrast on InstantAnalysis/Account/SystemConfig/SplashScreen, broken flag emojis, and Tailwind v3.4 `aria-[invalid=true]:*` selectors (#264).

### Performance

- Route-level lazy loading reduced login initial JS bundle by 68.1% raw (61.5% gzip); Dashboard now uses aggregated stats endpoints and live trace uses bounded buffering (#264).
- Offloaded audit slicing and FTS5 queries from the async event loop, hardened HardGate/OSV/resume/worker orchestration, and optimized incremental blackboard and checkpoint writes (#264).

## [4.0.0] - 2026-11-30

### Added

- A deterministic code index built with Tree-sitter, SQLite FTS5 and a call graph. Layer A combines source navigation, on-demand LSP and offline SAST. Optional Layer B adds Joern CPG or CodeQL data-flow evidence.
- Six audit phases from Baseline and Architect through Parallel Hunt, Critic, Verifier and Report. HardGate checks source citations before independent review. The Shared Blackboard tracks signals, slices, candidates and verdicts.
- The V3 terminal workbench exposes the live execution tree, slice coverage, evidence chains, cache usage, active duration and estimated cost. Agent reports are available as Markdown, JSON, HTML and WeasyPrint PDF.

### Changed

- New tasks use audit engine v2. A full-repository deep scan is the default. Risk-weighted coalescing groups related work without truncating the plan by audit profile. Use `target_files` and `exclude_patterns` to narrow the review.
- The v4.0.0 default branch and deployment links move to `master`. The sandbox uses a base image and optional JVM/Go, native and deep-analysis images.

### Fixed

- The Critic reviews candidates from the same file sequentially, preventing two concurrent reviews from discarding both as duplicates.
- Recoverable interruptions get at most one automatic retry at each recovery tier. Manual checkpoint resume retains completed slices and reviews. Superseded attempts remain visible and time spent waiting to resume is excluded from active duration.
- The frontend serves the SPA entry point with no-cache headers so a cached page does not request obsolete asset bundles after an upgrade.

### Performance

- Incremental `blackboard_delta` writes and in-place updates for live and review checkpoints reduce repeated serialization and database growth on long runs.
- On a leak-free 274-case stratified sample of OWASP BenchmarkJava v1.2, the standard engine scored 93.0% macro Youden’s J, with 93.0% recall, 0.0% FPR, 100.0% precision and 96.4% F1. The run used 48.2M tokens, with an 82.8% prompt cache hit rate, in 35m 49s of active time (approximately US$2.44). [Results and methodology](README.md#-benchmark-evaluation)

### Breaking Changes & Upgrade Notes

- Legacy v1 engine tasks created by DeepAudit v3 remain available as read-only history. Create a new v2 task to audit the project again. Checkpoint resume applies to v2 tasks.
- Back up PostgreSQL and uploaded projects and retain the deployment’s existing strong `SECRET_KEY`. Compose automatically runs `alembic upgrade head` before serving the API. For a source installation, run `uv run alembic upgrade head` from `backend/`.
- The production audit engine removes ChromaDB, LangChain and the earlier RAG pipeline. Deterministic indexing uses the checked-out source. Prepare the modular sandbox images required by your languages and selected engine. [Deployment guide](docs/DEPLOYMENT.md)

## [3.0.1] - 2025-12-16

### Fixed
- **Agent Task Cancellation**: Fixed an issue where Agent tasks would continue running in the background after cancellation.
- **Event Streaming**: Resolved `UnboundLocalError` in `event_manager.py` and removed artificial delays to prevent event queue buildup.
- **Agent Timeout**: Increased Verification Agent timeout to 10 minutes to support complex PoC generation.
- **LLM Streaming**: Improved robustness of `stream_llm_call` with explicit string timeouts to prevent hanging.

## [3.0.0] - 2025-12-15

### Added
- **Multi-Agent System**: Introduced Orchestrator, Recon, Analysis, and Verification agents for autonomous security auditing.
- **RAG Integration**: Added Retrieval-Augmented Generation for better code understanding.
- **Docker Sandbox**: Implemented secure environment for tool execution.
