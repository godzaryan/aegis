# Local Inference Setup & Hardware-Pinned Models (`feat/akash-ai`)

> **Storage Rule:** Drive `C:` has only `13.11 GB` free, while `D:` has `247.96 GB` free. Keep all inference binaries, Ollama models, and `.gguf` weights on **`D:\Projects\FinalYearProject\local_models\`**.

## 1. Pinned Hardware Profiles (Defined in `backend/aegis/ai/providers/pinning.py`)

| Profile | Target PC | Candidate Model | Quantization | `num_ctx` | KV Cache | GPU Layers |
|---|---|---|---|---:|---|---|
| `PRESET_RTX3050TI_4GB` | Ryzen 7 5800H / 16 GB RAM / RTX 3050 Ti 4 GB | `Qwen3-4B-Instruct-2507` | `Q4_K_M` (~2.5–3.2 GB) | `4096` | `q8_0` | `99` (100% VRAM) |
| `PRESET_I3_8GB_CPU` | Intel i3 / Intel HD / 8 GB RAM | `Qwen3-1.7B` | `Q4_K_M` (~1.2–1.4 GB) | `2048` | `q8_0` | `0` (CPU) |

## 2. Live Engine Installation Commands (Run on `D:` When Ready for Live Inference)

### Option A — Prebuilt `llama-server.exe` (Recommended Primary)
1. Download the latest Windows x64 CUDA release zip from `https://github.com/ggml-org/llama.cpp/releases` into `D:\Projects\FinalYearProject\local_models\llama-bin\`.
2. Download `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (and `Qwen3-1.7B-Q4_K_M.gguf` for the 8 GB i3 test) into `D:\Projects\FinalYearProject\local_models\gguf\`.
3. Record exact SHA-256 digests before evaluation:
```powershell
Get-FileHash -Algorithm SHA256 'D:\Projects\FinalYearProject\local_models\llama-bin\llama-server.exe'
Get-FileHash -Algorithm SHA256 'D:\Projects\FinalYearProject\local_models\gguf\Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
```
4. Launch strictly bound to loopback with `Q8_0` KV cache:
```powershell
D:\Projects\FinalYearProject\local_models\llama-bin\llama-server.exe `
  -m D:\Projects\FinalYearProject\local_models\gguf\Qwen3-4B-Instruct-2507-Q4_K_M.gguf `
  -c 4096 --cache-type-k q8_0 --cache-type-v q8_0 -ngl 99 --host 127.0.0.1 --port 8081
```
5. Verify 100% GPU residency with `nvidia-smi` (no PCIe spill).

### Option B — Ollama Parity Backend (With Models Stored on `D:`)
```powershell
[Environment]::SetEnvironmentVariable("OLLAMA_MODELS", "D:\Projects\FinalYearProject\local_models\ollama", "User")
[Environment]::SetEnvironmentVariable("OLLAMA_FLASH_ATTENTION", "1", "User")
winget install Ollama.Ollama
# In a fresh terminal after install:
ollama pull qwen3:4b-instruct-2507-q4_K_M
ollama pull qwen3:1.7b-q4_K_M
```

## 3. Checksum Record
| Artifact | Expected Path | SHA-256 | Status |
|---|---|---|---|
| `llama-server.exe` | `D:\Projects\FinalYearProject\local_models\llama-bin\llama-server.exe` | `[PENDING DOWNLOAD]` | Not yet installed |
| `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` | `D:\Projects\FinalYearProject\local_models\gguf\...` | `[PENDING DOWNLOAD]` | Not yet installed |
| `Qwen3-1.7B-Q4_K_M.gguf` | `D:\Projects\FinalYearProject\local_models\gguf\...` | `[PENDING DOWNLOAD]` | Not yet installed |
