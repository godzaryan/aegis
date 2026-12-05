# ADR-006: SQLite WAL Persistence & Content-Addressed Artifact Store

- **Owner:** Tanisha Seal (`feat/tanisha-backend`) | **Reviewers:** Akash Kumar, Sanatan Jha
- **Date:** 2026-12-06
- **Status:** Accepted (WAL, Crash Reconciliation, Consent Artifacts & Backup/Restore Verified)

## Problem
AEGIS requires crash-safe task checkpoints, monotonic replayable SSE events (`Last-Event-ID`), immutable approval/execution audit records, and large binary/log outputs (screenshots, stdout/stderr, diffs) on Windows 11 laptops (`8-16 GB RAM`) without installing heavy database daemons.

## Alternatives Considered
1. **PostgreSQL + external queue (Celery/Redis):** Overkill for Stage A single-user local desktop execution; complicates offline clean-machine packaging.
2. **LangGraph `BaseCheckpointSaver` blobs only:** Opaque `ormsgpack` blobs cannot answer relational `/metrics`, immutable approval consumption, step/execution audit history, or `Last-Event-ID` event replay without split-brain synchronization (see Akash's ADR-002).
3. **SQLite WAL (`aiosqlite`) + Content-Addressed Local Filesystem (`artifacts/<sha256[:2]>/<sha256>`):** Selected.

## Decision Details (`backend/aegis/storage/`)
- **Database Configuration (`db.py`):** `PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`, `PRAGMA synchronous=NORMAL`. Parameterized SQL queries exclusively (`never expose raw SQL to LLM`).
- **Ordered Schema (`migrations/001_initial_schema.sql`):** Tracks versions in `schema_migrations` across `workspace`, `task`, `step`, `approval`, `execution`, `artifact`, `capability`, `repo_index`, `benchmark_run`, `event`, `job`, `checkpoint`, `preference`, and `settings`.
- **No Giant Blobs in SQLite (`artifacts.py`):** Logs, diffs, and screenshots are written atomically (`tempfile` + `os.replace`) keyed by 64-hex `SHA-256`, scrubbed of secrets for text kinds, verified by digest on read, and gated by explicit user consent (`X-AEGIS-Consent: true`) for sensitive artifacts.
- **Crash Safety (`store.py`):** On startup, `reconcile_inflight_tasks()` marks any interrupted `EXECUTING` task as `PARTIAL` rather than blindly re-executing mutating `R1`/`R2` writes before `R0` re-observation.
- **Non-Destructive Backup/Restore (`backup.py`):** Uses explicit `contextlib.closing(sqlite3.connect(...))` around `sqlite3.Connection.backup()` (preventing Windows file-lock errors) and SHA-256 manifest verification, rotating any pre-existing live DB to `<stem>.pre_restore_<ts>.db` rather than deleting existing user files.

## Revisit Trigger
- Revisit toward Stage B/C multi-writer database partitioning or PostgreSQL only if concurrent non-UI background workers induce measurable SQLite `SQLITE_BUSY` timeouts.
