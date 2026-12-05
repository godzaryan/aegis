# Storage Architecture, Migrations & Non-Destructive Recovery (`ADR-006`)

Owned by **Tanisha Seal** (`backend/aegis/storage/`).

## 1. SQLite WAL Configuration (`db.py`)
Every file-backed connection enforces:
- `PRAGMA journal_mode = WAL;`
- `PRAGMA foreign_keys = ON;`
- `PRAGMA busy_timeout = 5000;`
- `PRAGMA synchronous = NORMAL;`
- All queries use parameterized placeholders (`?`) and UTC ISO-8601 timestamps; raw SQL is never exposed to LLMs or external adapters.

## 2. Schema Entities (`migrations/001_initial_schema.sql`)

```mermaid
erDiagram
    workspace ||--o{ task : "scopes"
    task ||--o{ step : "contains"
    task ||--o{ approval : "requires"
    task ||--o{ execution : "logs"
    task ||--o{ event : "emits"
    task ||--o| job : "queues"
    task ||--o| checkpoint : "persists"
    artifact {
        text sha256 PK
        text kind
        integer consent_required
    }
    capability {
        text id PK
        text tool_id UK
        text risk
    }
    repo_index {
        text repo_id PK
        text commit_hash PK
    }
    benchmark_run {
        text id PK
        text task_set
    }
    preference {
        text key PK
    }
    settings {
        integer id PK
    }
```

Tracked via `schema_migrations(version, name, applied_at)`:
1. `workspace` (`id`, `root_path`, `label`, `created_at`)
2. `task` (`id`, `user_intent`, `state`, `created_at`, `updated_at`, `scope_json`, `workspace_id`, `retention_policy`, `idempotency_key`, `cancelled`, `error_message`, `final_report_json`)
3. `step` (`id`, `task_id`, `plan_index`, `tool_id`, `goal`, `state`, `retry_count`, `request_hash`, `idempotency_key`, `inputs_json`, `expected_outcomes_json`, `created_at`, `updated_at`, UNIQUE `(task_id, idempotency_key)`)
4. `approval` (`id`, `task_id`, `step_id`, `action_hash`, `nonce`, `scope_json`, `tool_id`, `args_json`, `decision`, `status`, `expires_at`, `consumed_at`, `created_at`, UNIQUE `(nonce)`)
5. `execution` (`id`, `step_id`, `task_id`, `attempt_number`, `input_hash`, `before_ref`, `after_ref`, `stdout_ref`, `stderr_ref`, `screenshot_ref`, `test_report_ref`, `result_json`, `verification_json`, `created_at`) - append-only history
6. `artifact` (`sha256`, `kind`, `path`, `redaction_class`, `size`, `consent_required`, `retained`, `created_at`, `deleted_at`)
7. `capability` (`id`, `tool_id`, `version`, `supported_builds_json`, `adapter`, `risk`, `verifier`, `args_schema_json`, `status`, `description`, `updated_at`)
8. `repo_index` (`repo_id`, `commit_hash`, `metadata_json`, `updated_at`)
9. `benchmark_run` (`id`, `model`, `params_json`, `hardware_json`, `task_set`, `metrics_json`, `csv_ref`, `created_at`)
10. `event` (`id`, `task_id`, `event_id`, `step_id`, `schema_version`, `type`, `timestamp`, `payload_json`, UNIQUE `(task_id, event_id)`)
11. `job`, `checkpoint`, `preference`, `settings` support tables.

## 3. Content-Addressed Artifacts, Consent & Audit Export
- Files are written atomically (`tempfile.mkstemp` + `os.replace`) at `artifacts/<sha256[:2]>/<sha256>` and digest-verified on read.
- Text kinds (`stdout`, `stderr`, `log`, `diff`, `report`, `jsonl`, `text`) pass through `redact_text` automatically before disk write.
- Sensitive artifacts (`consent_required=1`) refuse `GET /artifacts/{sha256}` and `DELETE /artifacts/{sha256}` unless `X-AEGIS-Consent: true` is supplied.
- `GET /tasks/{id}/export` builds a redacted JSONL audit trail combining task, steps, approvals, executions, and events.

## 4. Crash Recovery & Non-Destructive Backup / Restore Runbook
- **Crash Reconciliation:** Startup calls `store.reconcile_inflight_tasks()`, transitioning interrupted `EXECUTING` tasks to `PARTIAL` so incomplete `R1`/`R2` mutations are never blindly replayed without prior `R0` observation.
- **Create Consistent Backup (Safe While WAL Running):**
  ```powershell
  .\.venv\Scripts\python.exe scripts/backup_restore.py backup `
    --data-dir D:\Projects\FinalYearProject\local_data\aegis `
    --backup-dir D:\Projects\FinalYearProject\backups\aegis_2026_12_06
  ```
- **Restore Without Deleting Existing User Data (`storage/backup.py`):**
  1. Verifies `backup_manifest.json` SHA-256 digests for `aegis.db` and every backed-up artifact **before** modifying target files.
  2. Snapshots any existing `aegis.db` in `--target-data-dir` to `aegis.pre_restore_<UTC>.db` (preserving user DB state cleanly!).
  3. Restores backed-up artifacts **additively** (`if not dst_item.exists(): copy`) and leaves unrelated user files untouched (`test_artifacts_redaction_consent_and_non_destructive_restore`).
  ```powershell
  .\.venv\Scripts\python.exe scripts/backup_restore.py restore `
    --backup-dir D:\Projects\FinalYearProject\backups\aegis_2026_12_06 `
    --target-data-dir D:\Projects\FinalYearProject\local_data\aegis
  ```
