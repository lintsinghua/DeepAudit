# Changelog

All notable changes to this project will be documented in this file.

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
- On a leak-free 274-case stratified sample of OWASP BenchmarkJava v1.2, the standard engine scored 93.0% macro Youden’s J, with 93.0% recall, 0.0% FPR, 100.0% precision and 96.4% F1. The run used 48.2M tokens, with an 82.8% prompt cache hit rate, in 35m 49s of active time (approximately US$2.44). [Results and methodology](README_EN.md#-benchmark-evaluation)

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
