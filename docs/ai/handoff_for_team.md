# Team Integration Handoff (`feat/akash-ai`)

This branch keeps **zero edits outside Akash's owned folders** (`backend/aegis/ai/`, `backend/aegis/tools/verification/final/`, `backend/tests/ai/`, `knowledge/`, `docs/ai/`) so merging `main` will produce zero conflicts.

## 1. For Tanisha Seal (Contracts, API, SQLite, Broker)
1. **Canonical Contracts (`backend/aegis/contracts/`):**
   - `backend/aegis/ai/contracts_bridge.py` automatically imports `aegis.contracts` once present on `main` (and uses `_provisional_contracts.py` only until then).
   - Please verify field names in `_provisional_contracts.py` (`ActionRequest`, `ActionResult`, `VerificationResult`, `ApprovalDecision`, `SSEEvent`, `TaskState`, `ErrorCode`, `ModelResponse`) match your `aegis/contracts/` PR.
2. **Broker & Storage Protocols (`contracts_bridge.py`):**
   - `WorkflowRunner` expects two async protocols:
     - `ToolBrokerProtocol`: `execute(request, approval=None) -> tuple[ActionResult, VerificationResult | None]` and `list_capabilities() -> list[dict]`.
     - `WorkflowStateStoreProtocol`: `save_checkpoint(task_id, snapshot)`, `load_checkpoint(task_id)`, `append_event(event)`, `is_cancelled(task_id)`, `save_artifact(content, kind)`.
   - Per **ADR-002**, no LangGraph `BaseCheckpointSaver` adapter is required from you; `WorkflowRunner` saves clean JSON snapshots via `WorkflowStateStoreProtocol`.
3. **Endpoints (`POST /tasks`, `/approve`, `/cancel`):**
   - Wire `POST /tasks` -> `WorkflowRunner.run(...)`
   - Wire `POST /tasks/{id}/approve` -> `WorkflowRunner.resume(task_id, approval=ApprovalDecision(...))`
   - Wire `POST /tasks/{id}/cancel` -> `WorkflowRunner.cancel(task_id)`

## 2. For Subhrodeep Hati (Windows Recipes & Adapters)
- `KnowledgeIndex` (`backend/aegis/ai/retrieval/fts_store.py`) consumes `KnowledgeCard` JSON manifests containing: `doc_id`, `title`, `domain`, `capability_id`, `app`, `os_build`, `windows_edition`, `version`, `source_url`, `license`, `last_verified_date`, `trust_tier`, `excerpt`.
- Please keep recipe `tool_id`s synced with `list_capabilities()` so `WorkflowRunner` never rejects valid Windows tools.

## 3. For Sanatan Jha (Coding Adapters & Evaluation Harness)
- `RepoContextRetriever` routes `repo_inspect` and `search_symbols` strictly through `ToolBrokerProtocol` and invalidates cached context whenever `commit_hash` changes.
- `backend/aegis/ai/eval_pilot.py` provides `run_pilot_suite(...)` with `prompt_mode="unified" | "specialist"` for **H3 / E4**, `knowledge_index=None | kb` for **H4 / E3**, and `TaskBudget(max_retries_per_step=0|1|2)` for **H5 / E5**.

## 4. For Bithika Purkait (UI & Held-Out Custody)
- `WorkflowRunner` emits monotonic `SSEEvent`s (`task.state`, `plan.ready`, `approval.required`, `step.started`, `step.result`, `verification.result`, `task.error`).
- `FinalVerifier` outputs `FinalReport(requested, final_state, verdict, done, not_done, evidence_refs, changed_files, next_human_action, limitations)` for the Task Summary view.
- `MemoryManager` exposes `export_preferences()` and `delete_preference()` for your `/memory/preferences` controls.

## 5. Clean-Clone Verification & Smoke Commands (`feat/akash-ai`)
```powershell
git clone -b feat/akash-ai https://github.com/godzaryan/aegis.git
cd aegis
# Create Python 3.11+ venv on D: with: pydantic httpx respx pytest pytest-asyncio aiosqlite langgraph ruff
python -m pytest backend/tests/ai -v
python backend/aegis/ai/cli_pilot.py --backend fake --limit 10 --run-adversarial
```
