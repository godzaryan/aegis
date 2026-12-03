# Local Inference Setup & Hardware-Pinned Models (`feat/akash-ai`)

> **Storage Rule:** Drive `C:` has only `13.11 GB` free, while `D:` has `247.96 GB` free. Keep all inference binaries, Ollama models, and `.gguf` weights on **`D:\Projects\FinalYearProject\local_models\`**.

## 1. Pinned Hardware Profiles (Defined in `backend/aegis/ai/providers/pinning.py`)

| Profile | Target PC | Candidate Model | Quantization | `num_ctx` | KV Cache | GPU Layers |
|---|---|---|---|---:|---|---|
| `PRESET_RTX3050TI_4GB` | Ryzen 7 5800H / 16 GB RAM / RTX 3050 Ti 4 GB | `Qwen3-4B-Instruct-2507` | `Q4_K_M` (~2.5–3.2 GB) | `4096` | `q8_0` | `99` (100% VRAM) |
| `PRESET_I3_8GB_CPU` | Intel i3 / Intel HD / 8 GB RAM | `Qwen3-1.7B` | `Q4_K_M` (~1.2–1.4 GB) | `2048` | `q8_0` | `0` (CPU) |

## 2. Live Engine Installation Commands (Run on `D:` When Ready for Live Inference)

### Option A — Prebuilt `llama-server.exe` CUDA (`b12948`, Installed & Verified on `D:`)
1. Prebuilt release assets `llama-b12948-bin-win-cuda-12.4-x64.zip` + `cudart-llama-bin-win-cuda-12.4-x64.zip` extracted to `D:\Projects\FinalYearProject\local_models\llama-cuda\`.
2. Quantized GGUFs downloaded from HuggingFace (`unsloth/Qwen3-4B-Instruct-2507-GGUF` and `unsloth/Qwen3-1.7B-GGUF`) to `D:\Projects\FinalYearProject\local_models\gguf\`.
3. **Important Runtime Flag Findings (Measured Live):**
   - `LlamaCppProvider` sends `chat_template_kwargs: {"enable_thinking": false}` by default (`enable_thinking=False`), reducing `Qwen3-1.7B` CPU task latency ~3.5–4x (`64.7s` -> `7.5–17.6s`) without requiring manual CLI flags.
   - Do **not** rely on `llama-vulkan` (`b12948`) on hybrid AMD Radeon (`27.20`) + NVIDIA Optimus laptops: `--list-devices` timed out after 8s even with `VK_LOADER_LAYERS_DISABLE=*implicit*`. Use pure CPU (`-ngl 0 -t 4`) on iGPU / Intel HD machines.
4. Launch strictly bound to loopback with `Q8_0` KV cache:
```powershell
# RTX 3050 Ti 4 GB Primary (3285-3360 MiB VRAM used, 603-678 MiB free)
D:\Projects\FinalYearProject\local_models\llama-cuda\llama-server.exe `
  -m D:\Projects\FinalYearProject\local_models\gguf\Qwen3-4B-Instruct-2507-Q4_K_M.gguf `
  -c 4096 --cache-type-k q8_0 --cache-type-v q8_0 -ngl 99 -np 1 --host 127.0.0.1 --port 8081

# Weakest PC / 8 GB i3 CPU Fallback (1600.8 MB WorkingSet / 772.8 MB Private RAM)
D:\Projects\FinalYearProject\local_models\llama-cuda\llama-server.exe `
  -m D:\Projects\FinalYearProject\local_models\gguf\Qwen3-1.7B-Q4_K_M.gguf `
  -c 2048 --cache-type-k q8_0 --cache-type-v q8_0 -ngl 0 -t 4 --reasoning off --reasoning-budget 0 -np 1 --host 127.0.0.1 --port 8082
```

### Option B — Ollama Parity Backend (With Models Stored on `D:`)
```powershell
[Environment]::SetEnvironmentVariable("OLLAMA_MODELS", "D:\Projects\FinalYearProject\local_models\ollama", "User")
[Environment]::SetEnvironmentVariable("OLLAMA_FLASH_ATTENTION", "1", "User")
winget install Ollama.Ollama
# In a fresh terminal after install:
ollama pull qwen3:4b-instruct-2507-q4_K_M
ollama pull qwen3:1.7b-q4_K_M
```

## 3. Checksum Record (Measured `Get-FileHash -Algorithm SHA256`)
| Artifact | Verified Path | SHA-256 | Status |
|---|---|---|---|
| `llama-server.exe` (`b12948`) | `D:\Projects\FinalYearProject\local_models\llama-cuda\llama-server.exe` | `9C8CA4E917DFAFB28B9A28DB28BB7A7A4E11D4E4FDA7D8D4CAF7372FEAF1A98E` | Verified (`CUDA0` OK) |
| `llama-server-impl.dll` (`b12948`) | `D:\Projects\FinalYearProject\local_models\llama-cuda\llama-server-impl.dll` | `49A80C56D288AE30EDA0E2A5683A11697367F34444C3C10A444D44035A52E961` | Verified |
| `ggml-cuda.dll` (`b12948`) | `D:\Projects\FinalYearProject\local_models\llama-cuda\ggml-cuda.dll` | `949CE559A59720BBF49C905DCB484D4176A6F2C2889BFE7D38CA1114694C0185` | Verified |
| `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` (`2,497,281,120 B`) | `D:\Projects\FinalYearProject\local_models\gguf\Qwen3-4B-Instruct-2507-Q4_K_M.gguf` | `3605803B982CB64AEAD44F6C1B2AE36E3ACDB41D8E46C8A94C6533BC4C67E597` | Verified (matches HF LFS ETag) |
| `Qwen3-1.7B-Q4_K_M.gguf` (`1,107,409,472 B`) | `D:\Projects\FinalYearProject\local_models\gguf\Qwen3-1.7B-Q4_K_M.gguf` | `B139949C5BD74937AD8ED8C8CF3D9FFB1E99C866C823204DC42C0D91FA181897` | Verified (matches HF LFS ETag) |
| `qwen2.5-coder-3b-instruct-q4_k_m.gguf` (`2,104,932,800 B`) | `D:\Projects\FinalYearProject\local_models\gguf\qwen2.5-coder-3b-instruct-q4_k_m.gguf` | `724FB256BEC1FF062B2F65E4569E871AD2E95AB2A3989723D1769C54294730B7` | Verified (`E1` comparator, HF ETag match) |
