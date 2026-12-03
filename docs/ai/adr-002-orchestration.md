# ADR-002: Workflow Orchestration — Custom Async FSM vs. LangGraph

- **Owner:** Akash Kumar (`feat/akash-ai`) | **Reviewers:** Tanisha Seal, Sanatan Jha
- **Date:** 2026-12-03
- **Status:** Accepted (Spike Measured)

## Problem
AEGIS requires a deterministic, pausable, crash-recoverable workflow orchestrator for `A-02` (`RECEIVED -> ... -> COMPLETED / CANCELLED`) that enforces bounded retries (`<= 2`), human approvals (`approve_once` / `reject` / `modify_scope`), and persistence through Tanisha's SQLite `WorkflowStateStore`.

## Alternatives Evaluated
1. **LangGraph (`langgraph 1.2.25`)** with `StateGraph`, `interrupt()`, and `Command(resume=...)`
2. **Custom Pydantic Async FSM** persisting JSON state snapshots directly via `WorkflowStateStoreProtocol`

## Measured Spike Results (`backend/tests/ai/test_adr002_spike.py`)
Both implementations executed the exact 3 blueprint tasks over `FakeBroker`:
1. Folder create (`R1`) + verification (`PASS`)
2. Approval pause (`R2`) -> `approve_once` resume
3. Coding test failure -> `apply_patch` -> retry pass

| Metric | LangGraph Spike (`_spike_langgraph.py`) | Custom Async FSM (`_spike_fsm.py`) |
|---|---:|---:|
| Spike LOC | 128 | 151 |
| 3-Task Wall Time (FakeBroker) | **34.04 ms** | **1.43 ms** (~23.8x faster) |
| Pre-interrupt node runs on Task 2 resume | **2** (`['prep:0', 'prep:0']` — re-runs from line 1) | **1** (`['prep:0']` — exact once) |
| Checkpoint Format | Opaque `ormsgpack` + LangGraph `BaseCheckpointSaver` contract | **273 bytes** inspectable JSON aligned with SQLite `task`/`step`/`approval` tables |
| Python 3.14 Runtime Warnings | 17 `DeprecationWarning`s (`langsmith`) | **0 warnings** |

### Critical Bug Observed Live During Spike
During LangGraph Task 2, `Command(resume=...)` re-executed `run_step_node` from line 1, regenerating `ActionRequest.step_id` and breaking `canonical_action_hash()` (`Stale approval: action_hash mismatch`) until `step_id` was explicitly pre-pinned outside the node. In contrast, the Custom Async FSM naturally persists `pending_request` and `pending_hash` once upon pausing in `AWAITING_APPROVAL` and cleanly handles `modify_scope` without split-brain synchronization between `BaseCheckpointSaver` blobs and Tanisha's relational SQLite tables.

## Decision
Adopt **Custom Pydantic Async FSM** (`backend/aegis/ai/graph/`) per the blueprint's explicit ADR-002 gate (*fallback to custom FSM if LangGraph introduces >25% integration/complexity overhead without superior trace clarity*).

## Tradeoffs & Revisit Trigger
- **Tradeoff:** We maintain our own compact `state.py` / `nodes.py` / `edges.py` / `workflow.py` loop instead of LangGraph Studio visualization (not required for offline MVP).
- **Revisit if:** Multi-agent dynamic parallel fan-out beyond Stage A becomes mandatory post-MVP.
