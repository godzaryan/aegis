# Project AEGIS (`feat/akash-ai`) — AI Orchestration & Safety Architecture

**Owner:** Akash Kumar | **Status:** Solo Core & Live Local Inference Verified (`commit e958f6b+`)

---

## 1. System Topology & Strict Trust Boundaries

No LLM node, prompt template, or workflow transition ever imports `subprocess`, `shutil`, `os.remove`, or `pywinauto`. All inspection and mutation traverse typed Pydantic boundaries enforced by Tanisha's Policy Broker (`ToolBrokerProtocol`) and persisted via `WorkflowStateStoreProtocol`.

```mermaid
flowchart LR
    UI["Bithika React UI / FastAPI Routes"] -->|run / resume / cancel| Svc["AegisAIService (service.py)"]
    Svc --> Lock["Single asyncio.Lock Queue"]
    Lock --> FSM["WorkflowRunner (Custom Async FSM)"]
    FSM -->|BM25 + SQL Metadata| KB["KnowledgeIndex FTS5 (knowledge/)"]
    FSM -->|Commit-Invalidated R0| RepoCtx["RepoContextRetriever"]
    RepoCtx -->|ActionRequest| Broker["ToolBrokerProtocol (R0-R4 Policy Gate)"]
    FSM -->|Loopback HTTP + stream=True| Prov["LlamaCppProvider / OllamaProvider"]
    FSM -->|R0-R2 Typed ActionRequest| Broker
    Broker -->|ActionResult + VerificationResult| FSM
    FSM -->|StepOutcomeRecords + R0 Probes| Verifier["FinalVerifier (0-LLM)"]
    Verifier -->|FinalReport| UI
    FSM -->|Checkpoints + SSEEvent| Store["WorkflowStateStoreProtocol"]
```

### Trust Guarantees (`backend/aegis/ai/`)
1. **Contracts Bridge (`contracts_bridge.py`):** Imports canonical `aegis.contracts` once present on `main`, falling back transparently to `_provisional_contracts.py` (`USING_PROVISIONAL_CONTRACTS`) during isolated branch development.
2. **Server-Owned Risk & Scope (`broker` authority):** `WorkflowRunner` treats model `risk_hint` as advisory only; the broker independently assigns authoritative `R0–R4` risk tiers, blocks `R3/R4` tools (`uac_bypass`, `edit_policy_db`, `delete_arbitrary`), enforces Windows path containment (rejecting `..` traversal), and binds `R2` mutations to canonical `action_hash`, expiry, and single-use `nonce`.
3. **Loopback Isolation (`providers/base.py`):** `validate_loopback_url` accepts only `127.0.0.1`, `localhost`, or `::1` and fails closed on any non-loopback endpoint.
4. **Prompt Injection & Secret Isolation (`prompts/security.py`):** Repo files, UI trees, and tool outputs pass through secret redaction and `<untrusted_data>` wrapping (`</untrusted_data>` tag breakouts neutralized).
5. **No Self-Certification (`tools/verification/final/aggregator.py`):** `FinalVerifier` computes task verdicts (`PASS` / `FAIL` / `CANNOT_VERIFY`) solely from independent `StepOutcomeRecord` evidence and optional `R0` broker probes—never trusting model prose or empty `macro_steps=[]`.

---

## 2. Custom Async FSM (`ADR-002` Decision)

Following the measured `ADR-002` spike (`Custom FSM 0.58–1.43 ms` & `1x` pre-interrupt execution vs `LangGraph 16.06–34.04 ms` & `2x` `interrupt()` re-runs; `docs/ai/adr-002-orchestration.md`), `WorkflowRunner` implements an explicit, serializable state machine (`graph/edges.py`, `graph/workflow.py`):

```mermaid
stateDiagram-v2
    [*] --> RECEIVED
    RECEIVED --> CLASSIFIED --> SCOPED
    SCOPED --> PLANNED: grounded non-empty MacroSteps
    SCOPED --> BLOCKED: ambiguous / unsupported / empty plan / unknown tool
    PLANNED --> POLICY_CHECK: next ready MacroStep (depends_on satisfied)
    POLICY_CHECK --> AWAITING_APPROVAL: broker NEEDS_APPROVAL (R2)
    POLICY_CHECK --> READY: R0 / R1 or verified R2 approve_once
    POLICY_CHECK --> BLOCKED: denied / traversal / unmet dependency
    AWAITING_APPROVAL --> READY: approve_once (matching action_hash)
    AWAITING_APPROVAL --> SCOPED: modify_scope (replan budget)
    AWAITING_APPROVAL --> BLOCKED: reject or stale hash
    READY --> EXECUTING --> OBSERVED
    OBSERVED --> VERIFIED: broker PASS
    OBSERVED --> RETRY_BOUNDED: failure within max_retries_per_step<=2
    RETRY_BOUNDED --> POLICY_CHECK: retry_step with revised_args
    RETRY_BOUNDED --> REPLAN_BOUNDED: replan within max_replans
    VERIFIED --> NEXT_STEP --> POLICY_CHECK
    VERIFIED --> COMPLETED: all steps verified -> FinalVerifier PASS
    EXECUTING --> PARTIAL: crash interrupted write (refuse blind replay)
```

### Rolling-Horizon Planning & Crash Safety (`graph/nodes.py`, `budgets/manager.py`)
- **Macro-Plan + JIT Step Binding:** `TurnPlanOutput` emits macro goals; `read` discovery steps with known scope fill `proposed_args` directly (`1` LLM call), while dynamic/write steps needing runtime UI/search output bind concrete args via `StepBindingOutput` right before `POLICY_CHECK`.
- **Prompt Budget Fitting (`fit_prompt_payload`):** Bounds serialized prompt JSON under `max_prompt_chars` (default `11,000` chars) by trimming optional slices (`repo_context`, `retrieved_docs`, `observations`) before truncation.
- **Zero Blind Write Replay:** On process crash during `EXECUTING` (`uncertain_inflight_step_id`), `resume()` finalizes as `PARTIAL` (`CANNOT_VERIFY`) instead of re-executing an interrupted `R1/R2` write.

---

## 3. Section 20 Viva Defense Reference

| Question / Concern | Architectural Answer & Verified Evidence |
|---|---|
| **Why Custom Async FSM instead of LangGraph?** | Empirical `ADR-002` spike showed LangGraph `interrupt()` re-runs pre-interrupt nodes `2x` (mutating `action_hash`), emits `17` Python 3.14 deprecation warnings, and creates split-brain state vs Tanisha's relational SQLite tables. Custom FSM is `~24x` faster in fake benchmarks (`1.43 ms` vs `34.04 ms`) and saves compact JSON directly to `WorkflowStateStoreProtocol`. |
| **Why 4B & 1.7B models instead of Blueprint 20B–80B models?** | Akash's RTX 3050 Ti has `4096 MiB` VRAM (`~3.5 GB` usable) and a teammate runs an `8 GB` i3 with `0 GB` VRAM. `Qwen3-4B-Instruct-2507` (`Q4_K_M`, `Q8_0` KV cache) fits inside 4 GB VRAM (`3285–3360 MiB` used) with `10/10` dev pilot score; `Qwen3-1.7B` (`enable_thinking=False`) runs in `1600.8 MB` WS RAM on CPU (`9/10`, `p50=9.84s`). |
| **How are prompt injections & hallucinations stopped?** | External text is sanitized inside `<untrusted_data>` envelopes; invented tools fail closed in `WorkflowRunner`; unknown/R3/R4 tools, traversal, and stale R2 nonces fail `100/100` probes inside `FakeBroker`; `macro_steps=[]` blocks rather than silently completing; `FinalVerifier` requires independent `Verdict.PASS`. |
| **Why did Retrieval ON (`E3`) & Unified Prompt (`E4`) win?** | Controlled `N=10` live GPU ablations (`docs/ai/eval_results.md`): `retrieval=on` raised success from `9/10` (`0.10` false completion on `dev-ambiguous`) to `10/10` (`0.00` false completions); `unified` matched `specialist` `10/10` accuracy at lower latency (`p50=23.5s` vs `28.5s`) and fewer tokens (`17,279` vs `19,179`). |
| **What cannot be verified solely inside `feat/akash-ai`?** | Live integration with teammates' not-yet-merged `aegis.contracts`, FastAPI/SQLite runtime, OS/`pywinauto`/Playwright/git tool adapters, physical Intel i3 8 GB hardware run, and Bithika's blind held-out `S01–S42` evaluation. |
