# Tanisha Seal (`feat/tanisha-backend`) — Technical Research, Engineering Decisions & Phased Checklist

**Source Plan Audited:** `AEGIS_Tanisha_Seal.pdf` (12 pp., Individual Responsibility Plan 01 of 05) & `Project_AEGIS_Local_Multi_Agent_Windows_Assistant_Blueprint.pdf` (`pp. 4, 7, 12-19, 23-29`, sources `S19`, `S20`, `S34`, `S38`).

---

## 1. Verified Technical Research Findings (`Python 3.14.6` / Windows 11 Host)

1. **FastAPI `0.165.2` Native SSE (`fastapi.sse.EventSourceResponse`):**
   - Verified directly in `.venv` (`fastapi 0.165.2`, `starlette 1.10.0`, `uvicorn 0.55.0`) that FastAPI includes built-in `EventSourceResponse` and `ServerSentEvent(id=..., event=..., data=...)` supporting standard `Last-Event-ID` reconnect replay without requiring an extra `sse-starlette` third-party dependency.
2. **True Offline `/docs` Without External CDN Leakage (`docs/backend/security_and_api.md`):**
   - Default FastAPI Swagger UI pulls JS/CSS from `https://cdn.jsdelivr.net`, which fails offline acceptance (`AEGIS_Tanisha_Seal.pdf` p. 5) and violates external egress boundaries. Disabling default `docs_url` / `redoc_url` and serving a self-contained static explorer (`api/static/docs.html`) reading local `/openapi.json` guarantees zero CDN URLs (`scripts/check_local_only.py`).
3. **Python 3.14 Windows `sqlite3.connect` Resource Lock Finding (`storage/backup.py`):**
   - Python's standard `with sqlite3.connect(...) as conn:` commits/rollbacks transactions on `__exit__` **without calling `.close()`**, causing `PermissionError [WinError 32]` on `os.replace()` when restoring SQLite backups on Windows. Wrapping online `.backup()` connections in `contextlib.closing(sqlite3.connect(...))` eliminates the file-handle leak cleanly (`test_artifacts_redaction_consent_and_non_destructive_restore`).
4. **Windows NTFS Directory Junction Escape Protection (`tools/policy/rules.py`):**
   - Naive string prefix checks miss NTFS directory junctions (`cmd /c mklink /J`). `PolicyRules` checks explicit `..` traversal AND canonicalizes paths via `os.path.realpath()` right before validation and again immediately before `adapter.act()` (`TOCTOU` defense in depth) alongside protected `.db` / `.db-wal` / `.db-shm` / `.env` / `.git/` / `tools/policy/` / `C:\Windows` blocklists (`test_path_traversal_protected_db_and_windows_junction_escape_blocked`).
5. **FastAPI Dependency Injection Without Ruff `B008` Debt:**
   - Using `ContainerDep = Annotated[AegisContainer, Depends(get_container)]` eliminates `B008` lint violations cleanly across all 17 routes.
6. **Clean Layered Acyclic Package Architecture (`contracts -> storage -> policy -> api`):**
   - Placing zero-dependency redaction primitives in `aegis/contracts/redaction.py` (re-exported by `aegis/tools/policy/redaction.py`) prevents circular imports between `storage` (artifact/audit redaction) and `tools/policy` (`PolicyBroker`).

---

## 2. Dependency-Based Completion Checklist (`feat/tanisha-backend`)

### Step 1 - Skeleton, Pinned Packaging & Shared Contracts
- [x] Create root repository skeleton (`README.md`, `.gitignore`, `.env.example`, `.github/`, `scripts/`), package `__init__.py` files, and editable `backend/pyproject.toml` (`setuptools`, `pythonpath = ["."]`, `asyncio_default_fixture_loop_scope = "function"`, verified `pip install -e "backend[dev]" --no-build-isolation`).
- [x] Implement canonical shared schemas & ports in `backend/aegis/contracts/` (`actions.py`, `states.py`, `events.py`, `ports.py`, `errors.py`, `api_models.py`, `redaction.py`, `__init__.py`) aligned 100% with Akash's `contracts_bridge.py`.
- [x] Export OpenAPI & JSON Schemas (`openapi.json`, `action_request`, `action_result`, `verification_result`, `approval_decision`, `sse_event`, `sample_sse_stream.txt`) into `docs/contracts/` via `scripts/export_contracts.py` and verify zero schema drift (`--check`).
- [x] Write and pass `backend/tests/contracts/test_contracts_schema.py`.

### Step 2 - SQLite WAL Persistence, Crash Recovery & Non-Destructive Backup
- [x] Implement `db.py` (WAL, FK, busy timeout, UTC timestamps, atomic parameterized transactions) and ordered migration runner (`migrations/001_initial_schema.sql`) creating all 14 required tables (`task`, `step`, `approval`, `execution`, `artifact`, `capability`, `repo_index`, `benchmark_run`, `workspace`, `event`, `job`, `checkpoint`, `preference`, `settings`).
- [x] Implement `ArtifactStore` (SHA-256 atomic writes, digest verification on read, redaction, sensitive consent & retention controls) and `repositories/` + `SQLiteWorkflowStateStore` satisfying `WorkflowStateStoreProtocol`.
- [x] Implement crash recovery (`reconcile_inflight_tasks()`), redacted JSONL audit export, and `backup_restore.py` / `backup.py` restoring safely without deleting user data.
- [x] Write and pass `backend/tests/storage/test_storage_sqlite.py`.

### Step 3 - Deterministic Policy Broker, R0-R4 Rules & Approval Tokens
- [x] Implement `ToolRegistry` (`registry.py`), `PolicyRules` (`rules.py`), `ApprovalGate` (`approvals.py`), `redaction.py`, and `PolicyBroker` (`broker.py`) implementing `ToolBrokerProtocol`.
- [x] Verify negative/adversarial tests (`test_policy_broker.py`): unknown tools, extra args, `R3`/`R4` risk spoofing, `..` traversal, real Windows `mklink /J` junction escape, protected DB/policy paths, shell metacharacters, expired/reused nonces, altered action hashes, dry-run non-mutation, post-cancel abort, and fail-closed independent `verify()`.

### Step 4 - Loopback FastAPI Server, SSE Replay, Bounded Queue & Mock Vertical Slice
- [x] Implement `LocalAuthGuard` (`security.py`: `127.0.0.1` bind check, random session token, loopback Origin/CSRF protection), offline zero-CDN `/docs` (`static/docs.html`), `TaskWorkerQueue`, and all 17 shared endpoints across `api/routes/`.
- [x] Implement synthetic virtual-FS domain adapters & `MockWorkflowRunner` in `fixtures/mock/` demonstrating `COMPLETED`, `AWAITING_APPROVAL` (`approve_once` / `reject` / `modify_scope`), and `CANCELLED` without touching host OS.
- [x] Verify full API test suite (`test_api_endpoints.py`: SSE monotonic `Last-Event-ID` reconnect replay, duplicate idempotency, malformed JSON, unauthorized/origin blocks, live `uvicorn 127.0.0.1` TCP probe) and zero-egress audit (`scripts/check_local_only.py`).

### Step 5 - ADRs, CI, Documentation & Team Integration Gates
- [x] Author `docs/adr/README.md`, `docs/adr/adr-004-security-policy.md`, `docs/adr/adr-006-sqlite-artifacts.md`, `docs/backend/{architecture,storage_and_recovery,security_and_api,licenses_and_sources,research_and_plan}.md`, `backend/requirements.lock`, `.github/workflows/ci.yml`, and PR template.
- [x] Verify exact package versions, OSI licenses, `METADATA` digests, and Blueprint primary sources (`S19`, `S20`, `S34`, `S38`) in `docs/backend/licenses_and_sources.md` + Mermaid ER diagram in `docs/backend/storage_and_recovery.md`.
- [x] Run cross-branch isolated merge test uniting `feat/tanisha-backend` + `origin/feat/akash-ai` (`USING_PROVISIONAL_CONTRACTS == False` with Akash's `WorkflowRunner` + `AegisAIService` wired to Tanisha's `PolicyBroker` + `SQLiteWorkflowStateStore`).
- [ ] Merge `feat/tanisha-backend` + `feat/akash-ai` into `main` on GitHub once team reviews, and wire Subhrodeep (`windows`/`desktop`/`browser`), Sanatan (`coding`/100-probe eval harness), and Bithika (`frontend`/`desktop`/held-out custody) via PRs.
