# ADR-003: Local Inference Engine & Model Selection

- **Owner:** Akash Kumar (`feat/akash-ai`) | **Reviewers:** Tanisha Seal, Sanatan Jha
- **Date:** 2026-12-03
- **Status:** Provisional (Hardware-Validated Shortlist; Live 40-Task Pilot Pending Engine Download)

## Problem
Select local Windows 11 inference runtimes (`L-01`, `L-02`) and quantized models that fit both Akash's **4 GB VRAM RTX 3050 Ti / 16 GB RAM** laptop and the weakest teammate's **8 GB RAM Intel i3 (0 GB VRAM)** PC while providing reliable JSON schema adherence, loopback-only isolation, and fast streaming cancellation.

## Hardware-Filtered Candidate Evaluation
Per measured host specs (`docs/ai/hardware_inventory.md`):
- **Excluded immediately (`>4 GB VRAM` / `>8–16 GB RAM`):** `Qwen3-Coder-Next 80B` (~47–52 GB), `Qwen3-Coder-30B-A3B` (~18–19 GB), `Devstral Small 2 24B` (~14–15 GB weights / 19–24 GB w/ KV), `gpt-oss-20b` (~12–16 GB + Harmony PEG fragility), `Qwen3-8B` (~6–7 GB), `Qwen2.5-Coder-7B` (~4.7–5.2 GB -> overflows 4 GB VRAM to ~2–5 tok/s).
- **Selected Hardware-Matched Candidates:**
  1. **Primary (4 GB RTX 3050 Ti):** `Qwen3-4B-Instruct-2507` (`Q4_K_M`, ~2.5–3.2 GB, Apache 2.0) with `Q8_0` KV cache and `num_ctx=4096`. Non-thinking variant eliminates `<think>` token latency & grammar collision.
  2. **Weakest-PC Floor (8 GB i3 CPU):** `Qwen3-1.7B` (`Q4_K_M`, ~1.2–1.4 GB, Apache 2.0) at `num_ctx=2048`.
  3. **Pilot Comparator (`E1`):** `Qwen2.5-Coder-3B-Instruct` (`Q4_K_M`, Apache 2.0) or `Qwen3-4B` (`/no_think`).

## Runtime Decision (`LlamaCppProvider` + `OllamaProvider`)
1. **Use prebuilt `llama-server.exe` Windows CUDA binary** (`backend/aegis/ai/providers/llamacpp.py`) as primary runtime instead of `llama-cpp-python` (which suffers Windows MSVC/CUDA build breakage).
2. **Maintain HTTP contract parity with `OllamaProvider`** (`backend/aegis/ai/providers/ollama.py`), enforcing:
   - Strict loopback validation (`127.0.0.1` / `localhost` / `::1` only).
   - `stream=True` token accumulation so `cancel(task_id)` aborts sockets mid-generation.
   - Explicit `num_ctx` (`4096` / `2048`) and **single JSON Schema output** without mixing `tools` + `format`.
   - 1-shot schema validation repair (`max_schema_repairs=1`) and `verify_pinned_sha256` support.

## Evidence Observed So Far
- Contract parity, loopback security, streaming abort, SHA-256 verification, and 1-shot JSON repair verified offline in `backend/tests/ai/test_providers_http_parity.py` (`respx`).
- **Pending before removing Provisional label:** Install `llama-server.exe` + `Ollama` onto `D:\` (`docs/ai/models.md`), run `eval_pilot.py` across the dev pilot on RTX 3050 Ti and smoke-test `Qwen3-1.7B` on the 8 GB i3 PC, and append measured `P50/P95`, RAM/VRAM, and success rates here.
