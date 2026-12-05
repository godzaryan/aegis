# Project AEGIS — Local-First Multi-Agent Windows Assistant

**Owner of Repository Skeleton, Contracts, SQLite Storage, Policy Broker, FastAPI Server & CI:** Tanisha Seal (`feat/tanisha-backend`)  
**Team Ownership Layout (One GitHub Repository):**
- `backend/aegis/{contracts,storage,tools/policy,api}/`, `backend/tests/{contracts,storage,policy,api}/`, `backend/pyproject.toml`, `fixtures/mock/`, `docs/{contracts,adr,backend}/`, `scripts/`, `.github/`, `.gitignore`, `.env.example`, `README.md` — **Tanisha Seal**
- `backend/aegis/ai/`, `backend/aegis/tools/verification/final/`, `backend/tests/ai/`, `knowledge/`, `docs/ai/` — **Akash Kumar** (`feat/akash-ai`)
- `backend/aegis/tools/{windows,desktop,browser,verification/windows}/`, `capabilities/windows/`, `fixtures/windows/`, `tests/windows/` — **Subhrodeep Hati**
- `backend/aegis/tools/{coding,verification/coding}/`, `evaluation/`, `fixtures/repos/`, `tests/coding/` — **Sanatan Jha**
- `frontend/`, `desktop/`, `release/`, `docs/ui/` — **Bithika Purkait**

## Local-Only & Security Rules
- Server binds strictly to **`127.0.0.1`** (default port `8000`, never `0.0.0.0`).
- All runtime state-changing API calls require the per-launch session token header (`X-AEGIS-Token` or `Authorization: Bearer`) plus allowed loopback `Origin`.
- Zero external network egress during runtime: local SQLite WAL, content-addressed artifacts on disk (`D:` recommended), and bundled zero-CDN `/docs`.
- Every OS/repo tool call traverses `PolicyBroker` (`R0` auto-read, `R1` reversible scoped write, `R2` human one-time approval bound to `action_hash`/`nonce`/`expiry`, `R3` blocked in MVP, `R4` always denied).

## Quickstart (From Repository Root on Windows)
```powershell
py -3.12 -m venv .venv   # or verified Python 3.11+ on D:
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock -e backend --no-deps --no-build-isolation
.\.venv\Scripts\python.exe -m pytest backend/tests/contracts backend/tests/storage backend/tests/policy backend/tests/api -v
.\.venv\Scripts\python.exe -m uvicorn aegis.api.app:app --host 127.0.0.1 --port 8000
```

## Non-Destructive Backup & Restore
Restore backed-up SQLite/artifact snapshots cleanly **without deleting existing user files or active workspace data** (details in [storage_and_recovery.md](docs/backend/storage_and_recovery.md)):
```powershell
.\.venv\Scripts\python.exe scripts/backup_restore.py restore --backup-dir <backup_path> --target-data-dir <data_dir>
```

## Documentation Index
- [docs/backend/architecture.md](docs/backend/architecture.md)
- [docs/backend/storage_and_recovery.md](docs/backend/storage_and_recovery.md)
- [docs/backend/security_and_api.md](docs/backend/security_and_api.md)
- [docs/backend/licenses_and_sources.md](docs/backend/licenses_and_sources.md)
- [docs/backend/research_and_plan.md](docs/backend/research_and_plan.md)
- [docs/adr/README.md](docs/adr/README.md) & [docs/contracts/README.md](docs/contracts/README.md)
