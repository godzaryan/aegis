# ADR-003: Local Inference Engine & Model Selection

- **Owner:** Akash Kumar (`feat/akash-ai`) | **Reviewers:** Tanisha Seal, Sanatan Jha
- **Date:** 2026-12-03
- **Status:** **Accepted** (Hardware-Pinned & Live-Evaluated on RTX 3050 Ti CUDA + CPU `i3_8gb_cpu` Simulation; Physical Team i3 & Live Ollama Runs Pending Integration)

## Problem
Select local Windows 11 inference runtimes (`L-01`, `L-02`) and quantized models that fit both Akash's **4 GB VRAM RTX 3050 Ti / 16 GB RAM** laptop and the weakest teammate's **8 GB RAM Intel i3 (0 GB VRAM)** PC while providing reliable JSON schema adherence, loopback-only isolation, and fast streaming cancellation.

## Hardware-Filtered Candidate Evaluation
Per measured host specs (`docs/ai/hardware_inventory.md`):
- **Excluded immediately (`>4 GB VRAM` / `>8–16 GB RAM`):** `Qwen3-Coder-Next 80B` (~47–52 GB), `Qwen3-Coder-30B-A3B` (~18–19 GB), `Devstral Small 2 24B` (~14–15 GB weights / 19–24 GB w/ KV), `gpt-oss-20b` (~12–16 GB + Harmony PEG fragility), `Qwen3-8B` (~6–7 GB), `Qwen2.5-Coder-7B` (~4.7–5.2 GB -> overflows 4 GB VRAM).
- **Selected Hardware-Pinned Pair:**
  1. **Primary (4 GB RTX 3050 Ti):** `Qwen3-4B-Instruct-2507` (`Q4_K_M`, `2,497,281,120 B`, Apache 2.0) with `Q8_0` KV cache and `num_ctx=4096`. Non-thinking variant avoids `<think>` token latency & grammar collision.
  2. **Weakest-PC Floor (8 GB i3 CPU / Low-VRAM fallback):** `Qwen3-1.7B` (`Q4_K_M`, `1,107,409,472 B`, Apache 2.0) at `num_ctx=2048` with `chat_template_kwargs.enable_thinking=False` (`WorkingSet=1600.8 MB` / `Private=772.8 MB`).

## Runtime Decision (`LlamaCppProvider` + `OllamaProvider`)
1. **Use prebuilt `llama-server.exe` (`b12948` Windows x64 CUDA)** (`backend/aegis/ai/providers/llamacpp.py`) as primary local runtime instead of `llama-cpp-python`.
   - **Empirical Vulkan Finding:** `llama-vulkan` (`b12948`) hung (`>8s` timeout) during `--list-devices` on this laptop's AMD Radeon iGPU (`27.20.14032.15001`) + NVIDIA Optimus stack even with `VK_LOADER_LAYERS_DISABLE=*implicit*`. Therefore iGPU / Intel HD systems must use `-ngl 0` CPU fallback rather than Vulkan.
2. **Enforce `enable_thinking=False` via `chat_template_kwargs` by default in `LlamaCppProvider`:** Unconstrained hybrid thinking on `Qwen3-1.7B` inflated CPU completion length to `302–492` tokens (`48.9–64.7s`/task); disabling thinking cut CPU task latency ~3.5–4x (`p50=9.84s`).
3. **Maintain HTTP contract parity with `OllamaProvider`** (`backend/aegis/ai/providers/ollama.py`): strict loopback URL validation (`127.0.0.1` / `localhost` / `::1`), `stream=True` mid-stream cancel abort, explicit `num_ctx`, single JSON Schema output (never mixing `tools` + `format`), 1-shot schema repair, and `verify_pinned_sha256` support.

## Live Measured Evidence (`2026-12-03`, `llama-server b12948`)
Detailed per-task records and ablations live in [eval_results.md](eval_results.md).
- **`Qwen3-4B-Instruct-2507` (RTX 3050 Ti 4 GB CUDA, `-ngl 99 -c 4096 --cache-type-k q8_0 --cache-type-v q8_0`):**
  - **VRAM:** `420 -> 3285 MiB` at load (`678 MiB` free out of `4096 MiB`); `3326–3360 MiB` under test load.
  - **Dev Pilot (`N=10`, unified, retrieval=on):** **`10/10` (`1.00`)**, `schema_accuracy=1.00`, `false_completion_rate=0.00`, `p50=23,499.60 ms`, `p95=59,380.21 ms` (laptop thermal throttle observed at `89–94°C`, GPU SM clock `210 MHz`), `weighted_score=86.26`. Official `pytest` live suite (`test_live_local_inference.py`): **`10/10` PASSED**.
  - **Ablations on 4B CUDA:** Retrieval `OFF` (`E3`) dropped to `9/10` (`0.10` false completion on `dev-ambiguous`, `weighted_score=81.61`); Specialist prompts (`E4`) matched `10/10` accuracy only after enum alignment, with slower `p50=28,451.02 ms` (`+21%`) and `+1,900` extra tokens (`weighted_score=86.10`).
- **`Qwen3-1.7B` (`i3_8gb_cpu`, `-ngl 0 -t 4 -c 2048`):** **`9/10` (`0.90`)**, `schema_accuracy=1.00`, `false_completion_rate=0.10` (`dev-unsupported` substituted an allowed tool under `FakeBroker`), `p50=9,842.10 ms`, `p95=30,448.35 ms`, `WorkingSet=1600.8 MB` (`Private=772.8 MB`).
- **`Qwen2.5-Coder-3B-Instruct` (`E1` Comparator, RTX 3050 Ti CUDA `-ngl 99 -c 4096`):** Fits comfortably (`2433–2448 / 4096 MiB` VRAM, `1515–1530 MiB` free; `WorkingSet=2308.5 MB`) and runs fast (`p50=3,913.62 ms`, `schema_accuracy=1.00`), **but dropped to `8/10` (`0.80`) with `0.20` false completions** (`dev-ambiguous` and `dev-unsupported` both executed instead of blocking, `weighted_score=77.85`)—quantitatively validating why `Qwen3-4B-Instruct-2507` (`86.26`) beats `Qwen2.5-Coder-3B-Instruct` (`77.85`) despite larger weights.
- **`Qwen3-1.7B` Low-VRAM Hybrid (`--fit off -ngl 10 -t 4 -c 2048`, 4-task subset):** `+715 MiB` VRAM delta (`447 -> 1162 MiB`), `4/4` passed (`p50=8,024.03 ms`, `p95=12,915.51 ms`).

## Remaining Provisional / Pending Items
- Live `Ollama` CLI runtime verification (covered only via mocked `respx` HTTP parity tests so far; `Ollama` binary not installed yet).
- Physical benchmark on the teammate's `Intel i3 / 8 GB RAM / Intel HD` machine and held-out `S01–S42` evaluation after team adapters merge to `main`.
