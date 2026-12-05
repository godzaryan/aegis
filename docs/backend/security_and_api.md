# Security Model, Policy Broker & Local FastAPI Specification

Owned by **Tanisha Seal** (`backend/aegis/api/`, `backend/aegis/tools/policy/`).

## 1. Local API Protection (`api/security.py`, `api/app.py`)
- **Strict Loopback Binding:** `validate_bind_host()` allows only `127.0.0.1`, `localhost`, or `::1`. Any attempt to bind `0.0.0.0` raises `ValueError`.
- **Random Per-Launch Token:** Generated with `secrets.token_urlsafe(32)`, compared using `hmac.compare_digest` via `X-AEGIS-Token` or `Authorization: Bearer`. Passing tokens in URL query params (`?token=...`) is rejected with `400 Bad Request` so secrets never leak in access logs.
- **Origin & CSRF Guards:** State-changing requests (`POST`, `PATCH`, `DELETE`) enforce allowed loopback `Origin` (`403` otherwise) and `Sec-Fetch-Site` validation alongside custom auth headers.
- **Offline Zero-CDN Docs (`GET /docs`):** Built-in local HTML page fetches `/openapi.json` directly with zero external CDN requests (`scripts/check_local_only.py`).

## 2. Endpoint Summary (Aligned With Common Contract p. 9)
| Endpoint | Auth | Behaviour / Guarantees |
|---|---|---|
| `GET /health` | Open (readiness) | Returns `bind_host="127.0.0.1"` and `storage_wal=true` |
| `GET /docs`, `/openapi.json` | Open (local) | Self-contained offline API reference + OpenAPI JSON |
| `POST /tasks` | Token | Validates scope/workspace, enforces bounded queue (`429` if full), supports duplicate `idempotency_key` deduplication, persists atomically & enqueues single-worker run (`202 Accepted`) |
| `GET /tasks/{id}` | Token | Returns persisted state, steps, plan, pending approval summary, final report & errors |
| `GET /tasks/{id}/events` | Token | Native `fastapi.sse.EventSourceResponse`; honors `Last-Event-ID` header for race-free SQLite replay + live streaming |
| `POST /tasks/{id}/approve` | Token | Enforces `approve_once`, `reject`, or `modify_scope` against server `approval_id`, `action_hash`, `nonce`, and UTC `expires_at` (`409` on replay/stale hash) |
| `POST /tasks/{id}/cancel` | Token | Idempotently marks task cancelled in SQLite, supersedes pending approvals, aborts worker, reports already-performed side effects honestly |
| `GET /tasks/{id}/export` | Token | Returns secret-redacted JSONL audit bundle |
| `GET /capabilities` | Token | Returns registered capability catalog (`supported`/`partial`/`unsupported`/`manual_only`/`unsafe`) |
| `POST /workspaces`, `GET /workspaces/{id}/diff` | Token | Validates canonical non-protected workspace root (`403` on traversal/protected dirs); returns redacted diff/index summary |
| `POST /eval/runs`, `GET /metrics` | Token | Persists benchmark metadata & returns live aggregated counts strictly from SQLite |
| `GET /settings`, `PATCH /settings` | Token | Validated runtime settings; rejects disabling `offline_only` or enabling `R3`/`R4` (`403`) |
| `GET /artifacts/{sha256}`, `DELETE /artifacts/{sha256}` | Token + Consent | Digest-verified reads & retention deletion; `X-AEGIS-Consent: true` required when sensitive |
| `GET /memory/preferences`, `DELETE /memory/preferences` | Token | Opt-in user preference inspection & deletion |

## 3. Policy Broker Enforcement (`tools/policy/`)
Every `ActionRequest` passes through the deterministic 9-step pipeline in `broker.py`:
`registry lookup & Pydantic args -> durable cancel & idempotency replay check -> PolicyRules (server R0-R4, path realpath/junction escape guard, protected DB/policy/system block, shell metacharacters, app/domain offline check) -> read-only precondition probe -> ApprovalGate (R2 challenge or atomic single-use nonce consume) -> execute (observe on R0/dry_run, act after revalidating scope on R1/R2) -> redact -> independent read verify -> immutable SQLite execution persistence`.
