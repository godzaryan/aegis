# Architecture Decision Records (ADR Index)

Maintained by **Tanisha Seal** (`feat/tanisha-backend`) per Blueprint Section 19.

| ADR ID | Decision | Owner | Status | Location | Revisit Trigger |
|---|---|---|---|---|---|
| **ADR-001** | Control hierarchy: Native API > UIA > Browser DOM > vision fallback | Subhrodeep Hati | Pending domain branch | `[PENDING feat/subhrodeep-windows]` | UIA failure rate unacceptable |
| **ADR-002** | Workflow orchestration: Custom Async FSM vs. LangGraph | Akash Kumar | **Accepted** | `docs/ai/adr-002-orchestration.md` (`feat/akash-ai`) | Multi-agent parallel fan-out required post-MVP |
| **ADR-003** | Local inference engines & hardware-pinned models (`Qwen3-4B` / `Qwen3-1.7B`) | Akash Kumar | **Accepted** | `docs/ai/adr-003-models.md` (`feat/akash-ai`) | Weakest-PC physical run fails |
| **ADR-004** | Deterministic Policy Broker, R0-R4 rules, approvals & redaction | Tanisha Seal & Sanatan Jha (Akash review) | **Accepted** | [adr-004-security-policy.md](adr-004-security-policy.md) | Any unauthorized action or bypass occurs |
| **ADR-005** | Git worktrees, patching, and isolated test runner | Sanatan Jha | Pending domain branch | `[PENDING feat/sanatan-coding]` | Uncommitted user changes overwritten |
| **ADR-006** | SQLite WAL + Content-Addressed Local Artifact Store | Tanisha Seal | **Accepted** | [adr-006-sqlite-artifacts.md](adr-006-sqlite-artifacts.md) | Job contention creates SQLite `BUSY` timeouts |
| **ADR-007** | React + Vite local browser UI before Tauri desktop shell | Bithika Purkait | Pending domain branch | `[PENDING feat/bithika-ui]` | Demo UX strictly requires native overlay packaging |
