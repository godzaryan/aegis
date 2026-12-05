# Backend Pinned Dependencies, Licenses & Primary Source Verification

**Owner:** Tanisha Seal (`feat/tanisha-backend`) | **Verified Environment:** Windows 11, Python `3.14.6`, SQLite `3.50.4`

## 1. Reproducible Installation From Pinned Lockfile
To avoid dependency drift while retaining flexible multi-team bounds in [pyproject.toml](../../backend/pyproject.toml), the verified backend runtime + dev closure is pinned in [requirements.lock](../../backend/requirements.lock):

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock -e backend --no-deps --no-build-isolation
```

*(CI runs against `Python 3.12` in `.github/workflows/ci.yml` using `pip install -e "backend[dev]"`; note `backend/pyproject.toml` supports Python `>=3.11`, and `.venv` on this host runs Python `3.14.6`.)*

## 2. Installed Package Versions, Licenses & Metadata Digests
All versions, OSI licenses, and `.dist-info/METADATA` SHA-256 prefixes below were inspected directly from `D:\Projects\FinalYearProject\aegis\.venv` on `2026-12-06`:

| Package | Pinned Version | License (from package `METADATA`) | `.dist-info/METADATA` SHA-256 Prefix |
|---|---|---|---|
| `aiosqlite` | `0.22.1` | MIT License | `cf3c8cc7397687f7` |
| `annotated-doc` | `0.0.7` | MIT | `7b36072110a2525e` |
| `annotated-types` | `0.8.0` | MIT | `614985b278f601b8` |
| `anyio` | `4.16.0` | MIT | `b184ac9cd097e2bb` |
| `certifi` | `2026.11.20` | MPL-2.0 | `940f90089b8c6f2b` |
| `click` | `8.5.1` | BSD-3-Clause | `63d23e734a4c6319` |
| `colorama` | `0.4.6` | BSD License | `7baed29eb50c3b29` |
| `fastapi` | `0.165.2` | MIT | `fa6b292dc115e925` |
| `h11` | `0.16.0` | MIT | `28f326098ac09fcb` |
| `httpcore` | `1.0.9` | BSD-3-Clause | `fe2d4fda61991289` |
| `httpx` | `0.29.0` | BSD-3-Clause | `913e53018d89da3a` |
| `idna` | `3.20` | BSD-3-Clause | `dbd8c14c1e4ca1e0` |
| `iniconfig` | `2.3.1` | MIT | `47c2c35d936f5c64` |
| `opentelemetry-api` | `1.46.1` | Apache-2.0 | `265253ff457e475c` |
| `packaging` | `26.4` | Apache-2.0 OR BSD-2-Clause | `f2fe7a3440ed0e67` |
| `pluggy` | `1.7.0` | MIT | `20ac8237e37f1d6e` |
| `pydantic` | `2.14.4` | MIT | `8f5e54d1880bfcdd` |
| `pydantic_core` | `2.50.5` | MIT | `c8f389fc4f222a4e` |
| `Pygments` | `2.21.0` | BSD-2-Clause | `1dde075570136774` |
| `pytest` | `9.2.0` | MIT | `006823d1759e40b4` |
| `pytest-asyncio` | `1.5.0` | Apache-2.0 | `4e072f8ce084c326` |
| `python-multipart` | `0.0.34` | Apache-2.0 | `7ae5098b90f36f21` |
| `respx` | `0.23.1` | BSD-3-Clause | `2dafdf292b8e1ad2` |
| `ruff` | `0.17.6` | MIT | `22eac4d0741add24` |
| `setuptools` | `84.2.1` | MIT | `24939b84ead30ff4` |
| `starlette` | `1.10.0` | BSD-3-Clause | `82f72dde2c5c3c55` |
| `typing_extensions` | `4.16.0` | PSF-2.0 | `b05084ca1d508798` |
| `typing-inspection` | `0.4.5` | MIT | `7306933907768b00` |
| `uvicorn` | `0.55.0` | BSD-3-Clause | `279504d2833e541c` |
| `wheel` | `0.48.0` | MIT | `e702fede719fefbb` |

All backend runtime dependencies carry permissive OSI-approved licenses (`MIT`, `BSD-3-Clause`, `BSD-2-Clause`, `Apache-2.0`, `PSF-2.0`, `MPL-2.0`). Python's built-in `sqlite3` module links SQLite `3.50.4` (Public Domain).

## 3. Primary Technical & Blueprint Sources Applied (`S19`, `S20`, `S34`, `S38`)
- **`[S19]` OWASP AI Agent Security Cheat Sheet** (`https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html`): Untrusted data separation, secret redaction before logs/exports, strict schema validation (`ConfigDict(extra="forbid")`), and non-prompt deterministic policy enforcement (`tools/policy/broker.py`).
- **`[S20]` Model Context Protocol Specification** (`https://modelcontextprotocol.io/specification/2025-11-25`): Explicit tool manifest registration, typed arguments, risk/scope separation, and structured action outputs (`contracts/actions.py`, `tools/policy/registry.py`).
- **`[S34]` LangGraph Persistent Thread Memory** (`https://langchain-ai.github.io/langgraph/cloud/concepts/threads/`): Thread/task checkpoint storage abstraction (`WorkflowStateStoreProtocol.save_checkpoint` / `load_checkpoint`) decoupling workflow orchestration from raw SQL (`storage/store.py`).
- **`[S38]` Microsoft Windows Application and Agent Security** (`https://learn.microsoft.com/en-us/windows/security/book/operating-system-agentic-security`): Least-privilege non-admin execution, UAC/admin separation (`R3`/`R4` denies), and canonical path / NTFS junction resolution (`os.path.realpath()` in `tools/policy/rules.py`).
- **Official Core Documentation Reviewed (from installed distribution metadata):**
  - FastAPI (`https://fastapi.tiangolo.com/`, including native `fastapi.sse.EventSourceResponse` in `0.165.2`)
  - Starlette (`https://starlette.dev/`)
  - Pydantic v2 (`https://pydantic.dev/docs/validation/latest/get-started/`)
  - `aiosqlite` (`https://aiosqlite.omnilib.dev`)
  - `httpx` (`https://www.python-httpx.org`) & `respx` (`https://lundberg.github.io/respx/`)
  - Ruff (`https://docs.astral.sh/ruff/`)
