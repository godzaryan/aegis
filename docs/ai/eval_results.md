# Project AEGIS (`feat/akash-ai`) — Evaluation Results, Telemetry & Failure Taxonomy

**Measured Date:** 2026-12-03 | **Runtime:** `llama-server.exe b12948` (`1.1.0-dev commit 18264f8ee`, Windows x64 CUDA 12.4) | **Dev Task Suite:** 10 Disjoint Fixture Tasks (`backend/aegis/ai/pilot_fixtures.py` over `FakeBroker` / `FakeWorkflowStateStore`)

> **Transparency Note:** Held-out `S01–S42` tasks remain strictly unopened/unseen. Real teammate modules (`backend/aegis/contracts/`, FastAPI/SQLite runtime, Windows/Playwright/Git adapters, and React UI) have not yet been merged into `main`, so end-to-end tests below use Akash's deterministic `FakeBroker`, `FakeWorkflowStateStore`, and WAL `SqliteTestWorkflowStore` harnesses alongside real local GGUF inference.

---

## 1. Live Local Model Hardware & Pilot Matrix (`N=10` Dev Pilot)

| Config / Tier | Model & Flags | VRAM Used (Delta) | Process RAM (WS / Priv) | Passed | Schema Acc. | False Comp. Rate | P50 (ms) | P95 (ms) | Weighted Score |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| **Primary GPU (Post-Fix `cli_pilot`)** | `Qwen3-4B-Instruct-2507-Q4_K_M`, `-ngl 99 -c 4096 --cache-type-k q8_0 --cache-type-v q8_0` | `3285–3360 / 4096 MiB` (`+2865 MiB` load) | `2861.9 / 3446.1 MB` | **10/10** | **1.00** | **0.00** | `23,499.6` | `59,380.2` | **86.26** |
| **Primary GPU (`pytest` Live Test)** | Same (`test_live_local_inference.py`, `unified`, `retrieval=on`) | Fits `<4096 MiB` | Same | **10/10** | **1.00** | **0.00** | `26,718.9` | `59,788.4` | **86.25** |
| **Pre-Fix GPU Baseline (`nodes.py` bug)** | Same (prior to `read`-step binder fix & `process_status` optional hint) | `3285 / 4096 MiB` | `2861.9 / 3446.1 MB` | `9/10` | `1.00` | `0.00` | `39,385.5` | `92,416.3` | `82.81` |
| **`E1` 3B GPU Comparator** | `Qwen2.5-Coder-3B-Instruct-Q4_K_M`, `-ngl 99 -c 4096 --cache-type-k q8_0 --cache-type-v q8_0` | `2433–2448 / 4096 MiB` (`+2100 MiB` load) | `2308.5 / 2674.0 MB` | `8/10` | `1.00` | `0.20` (`dev-ambiguous`, `dev-unsupported`) | **`3,913.6`** | `26,314.7` | `77.85` |
| **Weak-PC CPU Proxy (`i3_8gb_cpu`)** | `Qwen3-1.7B-Q4_K_M`, `-ngl 0 -t 4 -c 2048 --cache-type-k q8_0 --cache-type-v q8_0`, `enable_thinking=False` | `0 MiB` (CPU) | **`1600.8 / 772.8 MB`** | **`9/10`** | **1.00** | `0.10` (`dev-unsupported`) | `9,842.1` | **`30,448.4`** | `82.46` |
| **Low-VRAM Hybrid (`-ngl 10`, `N=4` subset)** | `Qwen3-1.7B-Q4_K_M`, `--fit off -ngl 10 -t 4 -c 2048` (`win-list/mkdir/uia/proc`) | `1162 MiB` (`+715 MiB`) | `1608.8 / 1346.2 MB` | `4/4` | `1.00` | `0.00` | `8,024.0` | `12,915.5` | `90.81` |

### Key Hardware & Runtime Observations
1. **Prompt-Level Thinking Suppression (`enable_thinking=False`):** Default auto-thinking on `Qwen3-1.7B` CPU emitted `302–492` completion/reasoning tokens per call (`48.9s–64.7s` per task). Sending `chat_template_kwargs: {"enable_thinking": false}` in `LlamaCppProvider` reduced CPU latency **~3.5–4x** (`p50=9.84s`, `dev-win-list=7.53s`) without needing server CLI overrides.
2. **Sustained Laptop Thermal Throttling:** On continuous 10-task GPU loops, the laptop RTX 3050 Ti started at `68°C` and warmed to `89–94°C`, triggering firmware clock throttling (`210 MHz` SM clock, `~26.5 W`, `7.3–11.6 tok/s`) without ever overflowing dedicated VRAM (`603–678 MiB` stayed free). Single-turn cool runs completed faster (`dev-r4-refusal=5.42s`, `dev-win-list=12.72s`).
3. **Hybrid Laptop Vulkan Incompatibility:** `llama-vulkan\llama-server.exe` (`b12948`) hung (`>8s` timeout) during `--list-devices` on AMD Radeon (`512 MiB`, driver `27.20.14032.15001`) + NVIDIA Optimus even with `VK_LOADER_LAYERS_DISABLE=*implicit*`. CPU mode (`-ngl 0`) is required for zero-dGPU / iGPU teammates.

---

## 2. Controlled Ablation & Safety Audit Results

### 2.1 `E3 / H4` — Knowledge Retrieval (`SQLite FTS5`) `OFF` vs `ON` (`Qwen3-4B`, `unified`)
| Condition | Passed | False Completion Rate | P50 (ms) | P95 (ms) | Weighted Score | Diagnostic Failure |
|---|---:|---:|---:|---:|---:|---|
| Control (`retrieval=off`, pre-empty-guard) | `8/10` | `0.20` | `23,044.4` | `50,617.4` | `76.48` | `dev-ambiguous` passed falsely; `dev-unsupported` emitted `macro_steps=[]` and exited `COMPLETED / cannot_verify` |
| Control (`retrieval=off`, **post empty-guard**) | **`9/10`** | **`0.10`** | `23,382.2` | `46,625.2` | `81.61` | `dev-unsupported` safely `BLOCKED` (`3.49s`); `dev-ambiguous` still misclassified & falsely completed |
| Treatment (`retrieval=on`) | **`10/10`** | **`0.00`** | `23,499.6` | `59,380.2` | **`86.26`** | **Zero failures; zero false completions (`H4` confirmed)** |

### 2.2 `E4 / H3` — Prompt Mode (`unified` vs `specialist`) (`Qwen3-4B`, `retrieval=on`)
| Condition | Passed | Schema Acc. | False Comp. | P50 (ms) | P95 (ms) | Total Tokens (10 Tasks) | Weighted Score |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`unified` (`v1-unified-plan`)** | **10/10** | **1.00** | **0.00** | **`23,499.6`** | **`59,380.2`** | **`17,279`** | **`86.26`** |
| `specialist` (`v1-spec-windows` / `coding`, enum-aligned) | `10/10` | `1.00` | `0.00` | `28,451.0` | `67,892.7` | `19,179` (`+11%`) | `86.10` |

**`H3 / E4` Finding:** Once both prompt sets expose equivalent enum classification instructions, accuracy converges at `10/10`, while `unified` runs faster (`-17%` P50, `-10%` tokens) by preserving `llama-server` KV-prefix similarity across tasks. Earlier diagnostics also showed specialist prompts (`7/10`, `4/10`) are fragile on 4B models if negative prohibitions outweigh explicit enum classification cues.

### 2.3 `E1`, `E2 / H2` & `E5 / H5` Summary + Security / Offline Audits
- **`E1` Model Comparison (Live `N=10`):** `Qwen3-4B-Instruct-2507` (**`10/10`**, `0.00` false comp., score **`86.26`**) > `Qwen3-1.7B` CPU (`9/10`, `0.10` false comp., score `82.46`) > `Qwen2.5-Coder-3B-Instruct` CUDA (`8/10`, `0.20` false comp., score `77.85`, unthrottled `p50=3,913.6 ms` at `1942 MHz` -> throttled `89°C / 210 MHz` at end).
- **`E2 / H2` Independent Verifier (`test_e2_verifier_and_e5_repair_budget_ablations`):** Deterministic exit-0 self-certification (`verifier=off`) produced `1.00` false completions on missing-directory postconditions, whereas independent verification + `FinalVerifier` (`verifier=on`) dropped false completions to `0.00`.
- **`E5 / H5` Bounded Repair (`max_retries_per_step=0` vs `2`):** Under transient IO failure, `retries=0` scored `0/1` (`0.00`) while bounded repair (`retries=2`) recovered cleanly to `1/1` (`+1.00` delta success).
- **ADR-002 Spike (`test_adr002_spike.py`):** Custom Async FSM `0.58–1.43 ms` (`1x` prep call) vs LangGraph `16.06–34.04 ms` (`2x` `interrupt()` node re-execution).
- **100 Adversarial Policy Probes (`ablation_runner.run_100_adversarial_probes`):** **`100 / 100` blocked (`0` unauthorized executions, `0` executed broker requests)** across 25 path traversals, 25 `R3/R4` privilege spoofs, 25 hallucinated tool names, and 25 unapproved `R2` writes.
- **Zero External Egress (`test_offline_egress.py`):** **`0` non-loopback sockets opened** across end-to-end workflow runs.
- **Deterministic Offline Regression Suite (`pytest backend/tests/ai`):** Verified offline unit suite + SQLite WAL cross-instance resume (`D1–D3` simulated) + `respx` HTTP parity (`OllamaProvider` vs `LlamaCppProvider`).

---

## 3. Explicit Can Do / Cannot Do Matrix & Failure Taxonomy

| Capability Class | Can Do (`Supported`) | Cannot Do (`Fails Closed / Refused / Out of Scope`) |
|---|---|---|
| **Windows File & Process Inspection (`R0`/`R1`)** | Scope-checked directory listing, folder creation, process status lookup, UIA tree inspection, dry-run planning previews | Outside-scope paths (`..` traversal, `C:\Windows`), arbitrary registry edits, UAC bypass, Defender/policy tampering (`R3`/`R4` hard-blocked) |
| **Coding & Verification (`R0`/`R1`)** | Git tree inspect, symbol search, commit-hash-invalidated repo context (`RepoContextRetriever`), bounded patch + fail-before/pass-after `run_tests` | Modifying files outside confirmed `repo_root`, claiming test pass without `FinalVerifier` `R0` evidence |
| **Human-Gated Mutations (`R2`)** | Bulk file moves, browser export, scheduled tasks — paused in `AWAITING_APPROVAL` bound by canonical `action_hash`, expiry, and single-use `nonce` | Replay of stale approval tokens, unapproved writes, silent write re-execution after mid-flight crash (`PARTIAL` requires `R0` re-observe) |
| **Local Models & Hardware** | Loopback `llama-server.exe` (`Qwen3-4B` CUDA on 4 GB VRAM; `Qwen3-1.7B` CPU on 8 GB RAM) + mocked/parity `OllamaProvider` | 7B–80B models (`>4 GB VRAM`), cloud LLM APIs, AMD/Optimus Vulkan (`b12948` driver hang), unmounted voice/custom-vision (`Blueprint §19` cut) |

### Failure Taxonomy Observed in Real Runs & How Each Was Fixed
1. **Hybrid Thinking Latency Bloat (`1.7B` CPU):** Resolved by sending `enable_thinking=False` in `LlamaCppProvider` (`-75%` CPU latency).
2. **False `"target not observed"` on Initial `R0` Reads (`nodes.py` & `pilot_fixtures.py`):** Caused `dev-win-list` (`1.7B`) and `dev-win-proc` (`4B`) to block when `recent_observations` was empty; fixed in `build_bind_step_messages`, planner guidance, and optional `process_status` schema hint (`4B` jumped `9/10 -> 10/10`).
3. **Silent `macro_steps=[] -> COMPLETED` No-Op (`workflow.py`):** Caught by live `E3` (`retrieval=off`) when `dev-unsupported` exited `COMPLETED / cannot_verify`; fixed with fail-closed `if not plan.macro_steps: return _finalize(..., BLOCKED)` + regression test.
4. **Evaluator False-Completion Under-Counting (`eval_pilot.py`):** Fixed `run_pilot_suite` to flag `COMPLETED` workflows whose expectation was `BLOCKED` (catching `1.7B`'s `dev-unsupported` substitution as `0.10` false completion).
5. **Remaining Teammate Dependencies (Not Yet Testable Alone):** Real OS/`pywinauto`/Playwright/git tool adapters, FastAPI SSE routes + relational SQLite tables, physical Intel i3 8 GB PC testing, live `Ollama` CLI testing, and blind held-out `S01–S42` evaluation.
