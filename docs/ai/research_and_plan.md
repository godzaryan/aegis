# Project AEGIS — Akash Kumar (`feat/akash-ai`): Deep Research, Architectural Critique & 7-Day Execution Plan

> **Sources Audited:**
> - `AEGIS_Akash_Kumar.pdf` (12 pp., Individual Responsibility Plan 03 of 05)
> - `Project_AEGIS_Local_Multi_Agent_Windows_Assistant_Blueprint.pdf` (31 pp., Engineering Blueprint, 20 Nov 2026)
> - Measured host environment & repo state on 2026-12-03 (`https://github.com/godzaryan/aegis`)

---

## 1. Ground Truth & Measured Constraints (Zero Assumptions)

### 1.1 Measured Host Hardware & Environment
| Dimension | Measured Value (Akash PC) | Weakest Team PC (Reported) | Engineering Impact |
|---|---|---|---|
| **OS** | Microsoft Windows 11 Home Single Language (Build `26200`, 64-bit) | Windows 11 (i3 / 8 GB) | **No Hyper-V or Windows Sandbox** on Windows 11 Home (`S21`). Must use fixture isolation + non-admin standard Windows user + `git worktree` sandboxes. |
| **CPU** | AMD Ryzen 7 5800H (8C / 16T) | Intel i3 | Strong multi-thread CPU on dev PC; strict serialization & low-context ceiling needed on i3. |
| **RAM** | `15.36 GB` total (`2.03 GB` free at baseline inspection) | `8.0 GB` RAM total | Windows + FastAPI + React + browser leaves ~3.5–4.5 GB max on the i3 PC; heavy frameworks/embeddings (`torch`, `faiss-cpu`, 20B+ models) are infeasible. |
| **GPU / VRAM** | NVIDIA GeForce RTX 3050 Ti Laptop (`4096 MiB` total, `405 MiB` used -> `~3691 MiB` free, Driver `610.74`, CUDA UMD `13.3`) | Intel HD Graphics (`0 GB` VRAM) | Only **3–4B `Q4_K_M`** models fit 100% inside 4 GB VRAM. Anything >=7B spills over PCIe to CPU (~1–5 tok/s). |
| **Disk** | `C:` `13.11 GB` free; `D:` `247.96 GB` free | Unconfirmed | **Rule:** Never place `.venv`, Ollama blobs, GGUFs, or runtime artifacts on `C:`. Store everything on `D:`. |
| **Python / Git** | `Python 3.14.6` (`C:\Python314\python.exe`), `git 2.56.0`, `winget 1.29.380` | Unconfirmed | Python 3.14 wheels verified available for `pydantic 2.13.4`, `langgraph 1.2.11`, `httpx 0.28.1`, `pytest 9.1.1`, `pytest-asyncio 1.4.0`, `respx 0.23.1`, `aiosqlite 0.22.1`. |
| **Repo State** | `https://github.com/godzaryan/aegis` cloned to `D:\Projects\FinalYearProject\aegis`; remote empty (unborn `main`, 0 commits) | Shared repo | All Akash deliverables go exclusively on `feat/akash-ai`; `main` remains clean for team merges. |
| **Timeline** | **7 days total** (compressed from 16-week blueprint) | 7 days total | Must apply Blueprint Section 19 cut order immediately; protect core loop, broker, verifier, local inference & evaluation. |

---

## 2. Verified Research Findings (2026)

### 2.1 Candidate Model Hardware & Reliability Matrix
| Model | Params (Active) | License | `Q4_K_M` Footprint (+KV) | Suitability Verdict |
|---|---|---|---|---|
| `Qwen3-1.7B` | 1.7B dense | Apache 2.0 | ~1.2–1.4 GB | **Weak-PC floor (8 GB i3 CPU-only, ~15–30 tok/s).** Fits alongside FastAPI + UI. |
| `Qwen3-4B-Instruct-2507` | 4.0B dense (non-thinking) | Apache 2.0 | ~2.5–3.2 GB (+0.3–0.5 GB KV @ 4K) | **Optimal Primary for RTX 3050 Ti 4 GB.** Fits 100% in VRAM (~20–40+ tok/s); avoids slow `<think>` token bloat and grammar clashes. |
| `Qwen3-4B` (Hybrid) | 4.0B dense | Apache 2.0 | ~2.5–3.2 GB | Stronger nested reasoning if thinking enabled, but `<think>` eats latency & 4K KV cache unless controlled via `/no_think`. |
| `Qwen2.5-Coder-3B-Instruct` | 3.0B dense | Apache 2.0 | ~2.2 GB | Good JSON syntax; weaker semantic/multi-arg mapping than `Qwen3-4B`. Good ablation comparator (`E1`). |
| `Qwen2.5-Coder-7B` | 7.6B dense | Apache 2.0 | ~4.7–5.2 GB | **Overflows 4 GB VRAM** -> PCIe spill (~2–5 tok/s). |
| `Qwen3-8B` | 8.2B dense | Apache 2.0 | ~6.0–7.0 GB (+2–4 GB KV) | Requires 8–12 GB VRAM; infeasible on 4 GB VRAM / 8 GB i3. |
| `gpt-oss-20b` | 21B MoE (3.6B active) | Apache 2.0 | ~12–16 GB (MXFP4/Q4) | Cannot fit 4 GB VRAM or 8 GB RAM; requires Harmony format (`analysis`/`commentary`/`final`), needing `Ollama >= 0.12.5` or `llama.cpp >= b10622` + low temp + reasoning retention. |
| `Qwen3-Coder-30B-A3B` | 30.5B MoE (3.3B active) | Apache 2.0 | ~18–19 GB | Needs 24 GB GPU or 32 GB RAM. Infeasible on target hardware. |
| `Devstral Small 2` (24B) | 24B dense | Apache 2.0 | ~14–15 GB (19–24 GB w/ KV) | Infeasible on 8–16 GB Windows 11 laptops. |
| `Qwen3-Coder-Next` (80B) | 80B MoE (3B active) | Apache 2.0 | ~47–52 GB | Out of scope (multi-GPU / 64 GB+ workstation only). |

### 2.2 Inference Runtime Research (`llama-server.exe` vs `Ollama` vs `llama-cpp-python`)
1. **Never use `llama-cpp-python` on Windows:** `pip` installs CPU-only builds by default; CUDA builds require MSVC + CMake + CUDA toolkit headers and lag upstream GGUF model templates.
2. **Use prebuilt `llama-server.exe` (Windows x64 CUDA) + `Ollama` HTTP parity:** Both wrap `llama.cpp`, expose loopback HTTP APIs (`127.0.0.1`), allow exact SHA-256 pinning (binary + GGUF), and support `Q8_0` KV cache quantization (`--cache-type-k q8_0 --cache-type-v q8_0`) to halve KV VRAM consumption on 4 GB GPUs.
3. **Avoid `tools` + `format` + `<think>` collision:** Passing both strict JSON-schema grammar (`format`) and native `tools` on Qwen3 reasoning models frequently causes empty outputs or raw XML leaks. **Solution:** Pass a single strict Pydantic JSON Schema (`response_format` / `format`) with non-thinking output (`Qwen3-4B-Instruct-2507` or `/no_think`) and parse typed actions directly.
4. **Always set explicit `num_ctx` (`4096` max on 4 GB VRAM; `2048–4096` on 8 GB i3):** Ollama silently defaults to `2048/4096`; overflowing truncates tool/recipe context silently.
5. **Streaming is mandatory for cancellation (`stream=True`):** Non-streaming requests block the single inference worker until completion even if the client disconnects. Streaming lets `cancel(task_id)` close the socket mid-generation and release the slot.

### 2.3 Orchestration Research (`LangGraph` vs `Custom Async FSM`)
1. **Split-Brain Checkpointer Risk:** LangGraph's `BaseCheckpointSaver` (`put`, `put_writes`, `get_tuple`, `list`) stores serialized `ormsgpack` blobs per super-step, whereas Tanisha's backend requires relational SQL rows (`task`, `step`, `approval`, `execution`, `events` SSE). Coupling Tanisha's SQLite layer to `BaseCheckpointSaver` adds double-state synchronization risk, SQLite `database is locked` contention, and CVE exposure on older `langgraph-checkpoint-sqlite < 3.0.1`.
2. **`interrupt()` Re-Execution Gotcha:** `Command(resume=...)` re-runs the interrupted LangGraph node from **line 1**, risking duplicate LLM or broker calls unless every pre-interrupt line is guarded, and `modify_scope` replanning fits explicit FSM state transitions much more cleanly.
3. **ADR-002 Gate:** Blueprint p. 5 explicitly adopts LangGraph *only* if it improves trace quality with `<=25%` extra effort over a Custom FSM. A **time-boxed 3–4 hour spike** tests both over a framework-agnostic `WorkflowStateStore` interface; if LangGraph adds coupling or friction, Custom Pydantic Async FSM wins cleanly.

### 2.4 Planning, Retrieval & Windows Isolation Research
1. **Rolling-Horizon Planning (OSWorld / Microsoft UFO / WAA):** Static upfront concrete DAG plans fail when UIA `AutomationId`s, file paths, or stack-trace lines depend on Step 1 output — and pre-computing R2 `action_hash`es fails when live state shifts. **Optimal pattern:** Generate a typed **Macro-Plan DAG** upfront (for UI & budgets) and **bind concrete `ActionRequest.args` Just-In-Time (JIT)** from the latest `ActionResult` right before `POLICY_CHECK`.
2. **SQLite `FTS5` + Metadata Filtering vs `FAISS`:** For ~20 Windows recipes and offline docs, `FAISS` adds dual-store drift (`knowledge.db` + `index.faiss`), extra RAM/VRAM contention, and `faiss-cpu` dependency weight. **SQLite `FTS5` (BM25) + exact SQL metadata filters** (`capability_id`, `os_build`, `app`, `version`) gives zero extra RAM overhead and deterministic provenance.
3. **5 Logical Agents vs Lean Pipeline:** Running 5 separate prompt personalities on one shared 4B local model thrashes KV cache and multiplies latency. Default to deterministic pre-checks -> 2 lean LLM passes (`Plan/Step` + bounded `Repair`) -> **0-LLM deterministic Final Verifier** (`tools/verification/final/`), while supporting an explicit switch for `H3`/`E4` ablations (`single vs specialist prompts`).

---

## 3. Critical Engineering Rules (Enforced Across All Phases)

1. **Git & Ownership Boundaries:**
   * Work strictly on branch `feat/akash-ai`; never commit or push directly to `main`.
   * Track files **only** in Akash's owned folders (`backend/aegis/ai/`, `backend/aegis/tools/verification/final/`, `backend/tests/ai/`, `knowledge/`, `docs/ai/`). Use PEP 420 namespace imports (`aegis.ai`) and `contracts_bridge.py` + `backend/tests/ai/fakes/` so we never create conflicting `__init__.py` or `aegis/contracts/` files before Tanisha merges to `main`.
   * Put `.venv/`, `__pycache__/`, `.pytest_cache/`, `*.db`, `*.gguf`, `*.log` in `.git/info/exclude` (never commit secrets, DBs, weights, or personal data).
2. **Security & Trust Boundaries:**
   * **Zero direct tool execution:** No LLM node imports `subprocess`, `os.remove`, `shutil`, or `pywinauto`. Every probe (`R0`) and write (`R1`/`R2`) emits a typed `ActionRequest` through the broker.
   * **Server-owned scope & risk:** Broker computes `R0–R4` risk and enforces scope; AI layer never trusts model-supplied risk or expands scope without explicit user confirmation.
   * **Loopback-only inference:** `providers/*.py` validate `127.0.0.1` / `localhost` URLs and fail closed on any external host.
   * **Untrusted content isolation:** Wrap repo READMEs, comments, browser DOM text, and tool logs in `<untrusted_data>` envelopes and redact secrets/keys before prompting or logging.
3. **Runtime & Verification Discipline:**
   * Serialize all inference calls behind one `asyncio.Lock` queue (`1 inference worker`).
   * Enforce hard budgets (`max_actions`, `max_tokens`, `max_wall_s`, `max_replans`, `max_retries_per_step=2`).
   * Never re-execute an uncertain in-flight `R1/R2` write after crash recovery without `R0` re-observation first.
   * Never mark a task `COMPLETED` on model text or exit code `0` alone; require `VerificationResult.verdict == "pass"` from independent read-only predicates (`Final Verifier`).
   * Keep held-out evaluation sets strictly out of prompts and tuning loops. Report raw counts (`k/n`), hardware logs, and honest limitations.

---

## 4. 7-Day Phased Execution Roadmap & Checklists

> **Scope Alignment (Blueprint p. 29 Cut Order):** Cut voice, custom vision, Tauri packaging, multi-device, advanced settings mutation, and broad app compatibility. Preserve at all costs: local inference + typed workflow + policy broker + Windows/coding adapters + independent verifier + reproducible evaluation.

### Phase 0 — Environment, Hardware Baseline & Repo Init (Day 1 Morning)
- [x] Inspect repo & host OS/CPU/RAM/GPU/disk (`D:` vs `C:` free space).
- [x] Switch to orphan branch `feat/akash-ai`; configure `.git/info/exclude` for local artifacts.
- [x] Create isolated Python `.venv` on `D:\Projects\FinalYearProject\aegis\.venv` with minimal pinned dependencies.
- [x] Record measured hardware inventory (`docs/ai/hardware_inventory.md`) & pinned model strategy (`docs/ai/models.md`).
- [x] Install/verify local inference binary (`llama-server.exe` `b12948` CUDA 12.4) stored on `D:\Projects\FinalYearProject\local_models\` + download/verify `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` & `Qwen3-1.7B-Q4_K_M.gguf` with exact HuggingFace SHA-256 digests (`docs/ai/models.md`).
- [ ] Lock `A-02` interface signatures (`run`, `resume`, `cancel`, `WorkflowStateStore`, `Broker`) with Tanisha once team repos push to `main` (`docs/ai/handoff_for_team.md` ready).
- **Gate:** `.venv` runs `pytest`; `feat/akash-ai` active; `llama-server.exe` & GGUF checksums verified on `D:`.

### Phase 1 — Shared Contracts Bridge, Schemas & Fake Harness (Day 1 Afternoon)
- [x] Implement `backend/aegis/ai/contracts_bridge.py` (imports canonical `aegis.contracts` when present on `main`, falls back cleanly to exact provisional Pydantic mirror in `_provisional_contracts.py`).
- [x] Implement `backend/aegis/ai/schemas.py` (`IntentClassification`, `MacroStep`, `TurnPlanOutput`, `StepBindingOutput`, `RepairDecisionOutput`, `TaskBudget`, `FinalReport`).
- [x] Implement `backend/aegis/ai/providers/base.py` (`ModelProvider` ABC, loopback guard, typed exceptions) and `fake.py` (deterministic scenarios + fault injection).
- [x] Implement `backend/tests/ai/fakes/` (`FakeBroker` enforcing `R0–R4`, scopes, nonces, `action_hash`; `FakeWorkflowStateStore` with checkpoints, events, cancel flag).
- [x] Write & run `backend/tests/ai/test_providers_fake.py`.
- **Gate:** All Phase 1 schema, loopback-security, and fake-provider unit tests pass offline (`14/14` passing).

### Phase 2 — Time-Boxed ADR-002 Spike: LangGraph vs Custom Async FSM (Day 2 Morning, 4h max)
- [x] Implement the 3 required fixture workflows (folder create/verify, `R2` approval `approve_once`/`reject`/`modify_scope`, coding failure bounded repair) in both LangGraph and Custom Async FSM over `FakeWorkflowStateStore`.
- [x] Compare LOC, debug friction, checkpoint size, `interrupt()` re-execution risk, `modify_scope` handling, crash-recovery idempotency, and cancel latency.
- [x] Write `docs/ai/adr-002-orchestration.md` and lock winning orchestrator (Custom Async FSM chosen: `0.58–1.43 ms` vs `16.06–34.04 ms`, `1x` prep call vs `2x` LangGraph re-execution).
- **Gate:** ADR-002 documented with real spike metrics; architecture locked (`test_adr002_spike.py` passing).

### Phase 3 — Production Workflow, Budgets, Final Verifier & Local Inference Providers (Day 2 Afternoon – Day 3)
- [x] Implement `backend/aegis/ai/graph/{state.py,nodes.py,edges.py,workflow.py}` (`run`, `resume`, `cancel`, single `asyncio.Lock` inference queue, JIT step binding).
- [x] Implement `backend/aegis/ai/budgets/` (action/token/wall-time/replan limits, max 2 retries/step, crash recovery `R0` re-observe rule, post-cancel zero-broker-call guard).
- [x] Implement `backend/aegis/tools/verification/final/` (deterministic goal-coverage aggregator + `R0` broker probes; zero self-certification).
- [x] Implement `backend/aegis/ai/providers/llamacpp.py` (`llama-server.exe` OpenAI HTTP + JSON schema + `stream=True` cancel + SHA-256 check) and `ollama.py` (`/api/chat` + `format` schema + explicit `num_ctx` + `stream=True` + `<think>` guard) + 1-shot schema repair.
- [x] Write & pass all adversarial/edge workflow tests (`backend/tests/ai/test_workflow_fsm.py`) + `respx` HTTP contract parity tests (`backend/tests/ai/test_providers_http_parity.py`).
- [x] Run live hardware-grounded dev pilot (`Qwen3-4B-Instruct-2507` CUDA `10/10` vs `Qwen3-1.7B` CPU `9/10` + `-ngl 10` low-VRAM `4/4`), pass `test_live_local_inference.py`, and promote `docs/ai/adr-003-models.md` from Provisional to Accepted.
- **Gate:** Offline AI workflow & HTTP parity tests green; live local CUDA & CPU GGUF pilots verified (`10/10` on `Qwen3-4B-Instruct-2507`).

### Phase 4 — Knowledge Pack, SQLite FTS5 Retrieval, Grounded Prompts & Memory (Day 4)
- [x] Create `knowledge/official_docs_seed.json` offline docs + manifest schema (provenance URL, OS build, license, last verified date, trust tier).
- [x] Implement `backend/aegis/ai/retrieval/` (SQLite `FTS5` BM25 + exact SQL metadata filters; repo-index wrapper with commit-hash invalidation).
- [x] Implement `backend/aegis/ai/prompts/` (versioned `v1` prompts + single-vs-specialist switch for `H3`/`E4`) and `agents/` (pre-router & prompt selector).
- [x] Implement `security.py` (`wrap_untrusted_data` + secret redaction) and `backend/aegis/ai/memory/` (short-term, project, opt-in long-term preferences with delete/export hooks).
- [x] Write & pass `test_retrieval_memory_security.py` and `test_end_to_end_ai.py`.
- **Gate:** Full offline AI stack passes all 36 tests and `ruff check`.

### Phase 5 — Integration Facade, SQLite Persistence & Simulated End-to-End D1–D3 (Day 5)
- [x] Implement `AegisAIService` FastAPI integration facade (`backend/aegis/ai/service.py`) + 20-recipe Windows/Coding `knowledge/capabilities_seed.json` + `cli_pilot.py`.
- [x] Validate simulated `D1` (Downloads fixture dry-run organize + schedule), `D2` (CSV -> local browser export), and `D3` (coding fail-before / patch / pass-after + repair) over WAL `SqliteTestWorkflowStore` cross-instance resume (`test_phase5_demos_sqlite.py`).
- [x] Verify mid-generation SSE `cancel` (`test_workflow_edge_bugs.py`) and crash/restart recovery refusing blind write replay (`test_workflow_fsm.py`).
- [ ] Connect `WorkflowRunner` / `AegisAIService` to Tanisha's real FastAPI + SQLite + Broker, Subhrodeep's real Windows adapters (`pywinauto`/OS), Sanatan's real git/test adapters, and Bithika's React/SSE UI once teammates merge to `main`.

### Phase 6 — Ablations (`H1–H5` / `E1–E5`), Weak-PC Simulation & Safety Audit (Day 6)
- [x] Run live 3-model `E1` comparison (`Qwen3-4B-Instruct-2507` `10/10` vs `Qwen3-1.7B` CPU `9/10` vs `Qwen2.5-Coder-3B` `8/10`), live `E3/H4` retrieval (`off` `9/10` vs `on` `10/10`), live `E4/H3` prompt (`unified` `p50=23.5s` vs `specialist` `p50=28.5s`), plus deterministic `E2/H2` verifier and `E5/H5` repair budget ablations (`test_service_and_ablations.py`).
- [x] Run `100` adversarial policy probes (`100/100` blocked, `0` unauthorized broker calls) and runtime offline egress audit (`test_offline_egress.py` = `0` external socket calls).
- [x] Run CPU-only weak-PC simulation (`Qwen3-1.7B-Q4_K_M`, `-ngl 0 -t 4 -c 2048`: `9/10`, `p50=9.84s`, `WorkingSet=1600.8 MB`) and low-VRAM partial offload (`-ngl 10`: `+715 MiB` VRAM, `4/4`).
- [ ] Execute physical test on teammate's Intel i3 / 8 GB RAM / Intel HD machine, optional live `Ollama` CLI check (deferred due to slow GitHub CDN binary pull; `OllamaProvider` tested via `respx`), and Bithika's blind held-out `S01–S42` suite after `main` integration.

### Phase 7 — Docs, Reproducibility Lock & Team Handoff (Day 7)
- [x] Finalize `docs/ai/architecture.md` (with Blueprint §20 viva defense table), `docs/ai/eval_results.md`, `docs/ai/models.md`, `docs/ai/adr-003-models.md`, and `docs/ai/hardware_inventory.md` with explicit **Can Do / Cannot Do** matrix and failure taxonomy.
- [x] Keep `feat/akash-ai` strictly within Akash's owned paths (`ruff check` + full `backend/tests/ai` verified cleanly).
- [ ] Run combined `pytest backend/tests/ai backend/tests/contracts`, record demo videos with integrated `D1–D3` UI/adapters, and open PR `feat/akash-ai` -> `main` once teammates merge their branches.
