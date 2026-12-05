# Project AEGIS Backend Architecture (`feat/tanisha-backend`)

**Owner:** Tanisha Seal (`A-01`, `A-03`, persistence/API portions of `A-02`, `R-01` setup/CI)

## 1. Layered Module Architecture

```mermaid
flowchart TB
    UI["Client / UI (127.0.0.1 + X-AEGIS-Token + Origin)"] --> API["FastAPI Routes (backend/aegis/api/)"]
    API --> Queue["TaskWorkerQueue (Stage A Single Worker Lock)"]
    API --> Storage["SQLiteWorkflowStateStore (storage/)"]
    Queue --> Runner["WorkflowRunnerProtocol (Mock or Akash AegisAIService)"]
    Runner -->|save_checkpoint / append_event / is_cancelled| Storage
    Runner -->|ActionRequest + ApprovalDecision| Broker["PolicyBroker (tools/policy/)"]
    Broker --> Rules["PolicyRules (R0-R4 + realpath/Junction + Protected Roots)"]
    Broker --> Approvals["ApprovalGate (hash + nonce + expiry in SQLite)"]
    Broker -->|observe / act / verify| Adapter["DomainAdapterProtocol (Mock / Subhrodeep / Sanatan)"]
    Storage --> SQLite["SQLite WAL (14 tables)"]
    Storage --> Art["Content-Addressed Artifacts (SHA-256 files)"]
```

Notice the strict acyclic dependency hierarchy:
- **L0 Contracts (`aegis/contracts/`):** `actions.py`, `states.py`, `events.py`, `errors.py`, `ports.py`, `api_models.py`, `redaction.py` - imports nothing above L0.
- **L1 Storage (`aegis/storage/`):** SQLite WAL `DatabaseManager`, ordered SQL migrations, `ArtifactStore`, `backup.py`, domain repositories, and `SQLiteWorkflowStateStore` - imports only L0.
- **L2 Policy Gate (`aegis/tools/policy/`):** `ToolRegistry`, `PolicyRules`, `ApprovalGate`, `PolicyBroker` - enforces server-owned security over L0 + L1.
- **L3 FastAPI Server (`aegis/api/`):** Loopback security middleware, per-launch token guard, offline `/docs`, bounded worker queue, SSE `EventSourceResponse` replay, DI container - imports L0 + L1 + L2 and binds any `WorkflowRunnerProtocol` (`MockWorkflowRunner` today; Akash's `WorkflowRunner` / `AegisAIService` on integration!).

## 2. Handoff Integration Points
- **With Akash (`feat/akash-ai`):** `aegis.contracts` matches `_provisional_contracts.py` field-for-field so `contracts_bridge.py` switches seamlessly (`USING_PROVISIONAL_CONTRACTS == False`); `SQLiteWorkflowStateStore` and `PolicyBroker` satisfy `WorkflowStateStoreProtocol` and `ToolBrokerProtocol`.
- **With Subhrodeep & Sanatan:** Domain tools register via `ToolRegistry.register(ToolRegistration(...))` adhering to `DomainAdapterProtocol` (`observe`, `act`, `verify`) with strict Pydantic `extra="forbid"` arg schemas.
- **With Bithika:** [docs/contracts/openapi.json](../contracts/openapi.json), JSON Schemas, offline `/docs`, `GET /tasks/{id}/events` SSE stream, session token enforcement, `/tasks`, `/approve`, `/cancel`, `/export`, and `/settings` are documented and verified.

## 3. Blueprint Section 20 Viva Defense Notes (M1 Lead)
| Viva Question | Evidence-Backed Design Answer |
|---|---|
| **Why local-first backend & zero external egress?** | Desktop assistants handle sensitive files/logs; server binds exclusively to `127.0.0.1` (`validate_bind_host`), blocks non-loopback `Origin` headers, serves bundled zero-CDN `/docs`, and passes `scripts/check_local_only.py` with `0` external network sockets. |
| **How are race conditions and rogue actions prevented?** | Bounded `asyncio.Lock` single-worker queue prevents concurrent desktop focus conflicts; every tool call crosses `PolicyBroker` (`validate -> cancel/idempotency -> scope/junctions -> preconditions -> R2 approval -> act -> independent verify -> immutable execution log`). |
| **What happens if the server crashes mid-action?** | Startup `reconcile_inflight_tasks()` detects tasks stuck in `EXECUTING` and transitions them to `PARTIAL` with a refusal to replay blind writes without `R0` re-observation (`test_storage_sqlite.py`). |
| **Why SQLite WAL + content-addressed files instead of Postgres or LangGraph checkpoints?** | Zero external DB service on 8 GB Windows machines, relational audit queries (`step`, `approval`, `execution`, `benchmark_run`), monotonic `Last-Event-ID` replay, and content-addressed files avoid bloating SQLite with screenshots (`ADR-006`). |
