# Hardware & Environment Inventory (`feat/akash-ai`)

Recorded: 2026-12-03T17:17+05:30 (Phase 0 verified measurements; no unmeasured claims).

## 1. Akash Kumar — Primary Development PC (Measured)
- **OS:** Microsoft Windows 11 Home Single Language, Version `10.0.26200` (Build `26200`), 64-bit
  - *Constraint:* Windows Sandbox and Hyper-V are unavailable on Windows 11 Home (`S21`).
- **CPU:** AMD Ryzen 7 5800H with Radeon Graphics (8 cores / 16 logical processors)
- **System RAM:** `15.36 GB` total (`2.03 GB` free during active IDE + browser session; close heavy apps before running local inference benchmarks)
- **GPU:** NVIDIA GeForce RTX 3050 Ti Laptop GPU
  - **VRAM:** `4096 MiB` total (`405 MiB` used by Windows desktop/browser -> `~3691 MiB` usable)
  - **Driver / CUDA UMD:** `610.74` / CUDA `13.3`
- **Disk Storage:**
  - `C:`: `13.11 GB` free (keep free; do **not** store `.venv`, GGUFs, or Ollama blobs here)
  - `D:`: `247.96 GB` free (store repo, `.venv`, local inference binaries, GGUF models, and local data here)
- **Toolchain:**
  - `Python 3.14.6` (`C:\Python314\python.exe`), `pip 26.3`, `git 2.56.0.windows.4`, `winget 1.29.380`
  - System Python already has `pydantic 2.13.4`, `langgraph 1.2.11`, `fastapi 0.139.0`, `httpx 0.28.1`, `respx 0.23.1`, `pytest 9.1.1`, `pytest-asyncio 1.4.0`, `aiosqlite 0.22.1`, `sqlite-vec 0.1.9`, `playwright 1.61.0`

## 2. Weakest Team PC (Reported by User — Pending Direct Measurement)
- **CPU:** Intel i3 (exact generation/model `[PENDING]`)
- **GPU:** Intel HD Graphics (`0 GB` dedicated VRAM; CPU inference only)
- **System RAM:** `8.0 GB` total
- **OS / Disk / Python:** `[PENDING teammate measurement]`
- **Target Model Tier:** `Qwen3-1.7B` (`Q4_K_M`, ~1.2–1.4 GB footprint, `num_ctx=2048–4096`)

## 3. Inference Engines & Models (Phase 0 Status)
- `ollama`: Not installed in PATH or `%LOCALAPPDATA%\Programs\Ollama` (`[PENDING setup on D:]`)
- `llama-server`: Scan in progress / `[PENDING pin & SHA-256 verification]`
- **Selected Hardware-Matched Candidates:**
  1. Primary (4 GB RTX 3050 Ti): `Qwen3-4B-Instruct-2507` (`Q4_K_M`, `Q8_0` KV cache, `num_ctx=4096`)
  2. Weak-PC / Fast Baseline (8 GB i3): `Qwen3-1.7B` (`Q4_K_M`, `num_ctx=2048–4096`)
  3. Optional Pilot Comparator (`E1`): `Qwen2.5-Coder-3B-Instruct` (`Q4_K_M`) or `Qwen3-4B` (`/no_think`)
  4. **Explicitly Excluded After Hardware Check:** `Qwen3-Coder-30B-A3B`, `Devstral Small 2 24B`, `gpt-oss-20b`, `Qwen3-Coder-Next 80B`, `Qwen3-8B` (exceed 4 GB VRAM / 8–16 GB Windows 11 memory budgets).
