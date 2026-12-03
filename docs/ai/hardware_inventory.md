# Hardware & Environment Inventory (`feat/akash-ai`)

Recorded: 2026-12-03T17:17+05:30 (Phase 0 verified measurements; no unmeasured claims).

## 1. Akash Kumar — Primary Development PC (Measured)
- **OS:** Microsoft Windows 11 Home Single Language, Version `10.0.26200` (Build `26200`), 64-bit
  - *Constraint:* Windows Sandbox and Hyper-V are unavailable on Windows 11 Home (`S21`).
- **CPU:** AMD Ryzen 7 5800H with Radeon Graphics (8 cores / 16 logical processors)
- **System RAM:** `15.36 GB` total (`2.03 GB` free during active IDE + browser session; close heavy apps before running local inference benchmarks)
- **GPU (Discrete):** NVIDIA GeForce RTX 3050 Ti Laptop GPU
  - **VRAM:** `4096 MiB` total (`405–447 MiB` desktop baseline -> `3516–3691 MiB` usable)
  - **Driver / CUDA UMD:** `610.74` / CUDA `13.3` (`WDDM`)
  - **Sustained Thermal Behavior (Observed):** Under continuous 10-task GPU loops, GPU temperature reached `89–94°C` and laptop power/thermal firmware throttled SM clock to `210 MHz` (`~26.5 W`), throttling generation to `~7.3–11.6 tok/s` while keeping `Qwen3-4B` inside dedicated VRAM (`3285–3360 MiB` used).
- **GPU (Integrated Low-VRAM Probe Target):** AMD Radeon(TM) Graphics (`512 MiB` dedicated UMA / `AdapterRAM=536870912`, Driver `27.20.14032.15001`)
  - *Vulkan Probe Result:* `llama-vulkan` (`b12948`) `--list-devices` timed out (>8s) even with `VK_LOADER_LAYERS_DISABLE=*implicit*` (Epic/OBS/Steam overlay layers also present in HKLM). Low-VRAM / iGPU fallback verified cleanly via `-ngl 0` pure CPU (`1600.8 MB` WS) and `-ngl 10` (`+715 MiB` VRAM).
- **Disk Storage:**
  - `C:`: `13.11 GB` free (keep free; do **not** store `.venv`, GGUFs, or Ollama blobs here)
  - `D:`: `247.96 GB` free (repo, `.venv`, `llama-cuda`, `gguf`, logs stored here)
- **Toolchain:**
  - `Python 3.14.6` (`C:\Python314\python.exe`), `pip 26.3`, `git 2.56.0.windows.4`, `winget 1.29.380`
  - Repo `.venv` (`D:\Projects\FinalYearProject\aegis\.venv`): `pydantic 2.14.4`, `httpx 0.29.0`, `respx 0.23.1`, `pytest 9.2.0`, `pytest-asyncio 1.5.0`, `aiosqlite 0.22.1`, `langgraph 1.2.25`, `ruff 0.17.6`

## 2. Weakest Team PC (Reported by User — Pending Direct Physical Measurement)
- **CPU:** Intel i3 (exact generation/model `[PENDING]`)
- **GPU:** Intel HD Graphics (`0 GB` dedicated VRAM; CPU inference only)
- **System RAM:** `8.0 GB` total
- **OS / Disk / Python:** `[PENDING teammate measurement]`
- **Measured Proxy on Dev Host (`-ngl 0 -t 4 -c 2048 --cache-type-k q8_0 --cache-type-v q8_0`):** `Qwen3-1.7B-Q4_K_M.gguf` used `WorkingSet=1600.8 MB` (`Private=772.8 MB`) and achieved `9/10` (`p50=9.84s`, `p95=30.45s`).

## 3. Inference Engines & Models (Verified Local Status on `D:`)
- `llama-server.exe` (`b12948`, CUDA 12.4): **Installed & Verified** at `D:\Projects\FinalYearProject\local_models\llama-cuda\llama-server.exe` (`CUDA0: RTX 3050 Ti`).
- `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (`2.33 GiB`) & `Qwen3-1.7B-Q4_K_M.gguf` (`1.03 GiB`): **Downloaded & SHA-256 Verified** (`docs/ai/models.md`).
- `ollama`: Not installed on host (`[PENDING optional teammate/Ollama CLI parity test]`).
- **Selected Hardware-Matched Candidates:**
  1. Primary (4 GB RTX 3050 Ti): `Qwen3-4B-Instruct-2507` (`Q4_K_M`, `Q8_0` KV cache, `num_ctx=4096`)
  2. Weak-PC / Fast Baseline (8 GB i3): `Qwen3-1.7B` (`Q4_K_M`, `num_ctx=2048–4096`)
  3. Optional Pilot Comparator (`E1`): `Qwen2.5-Coder-3B-Instruct` (`Q4_K_M`) or `Qwen3-4B` (`/no_think`)
  4. **Explicitly Excluded After Hardware Check:** `Qwen3-Coder-30B-A3B`, `Devstral Small 2 24B`, `gpt-oss-20b`, `Qwen3-Coder-Next 80B`, `Qwen3-8B` (exceed 4 GB VRAM / 8–16 GB Windows 11 memory budgets).
