# ADR-004: Deterministic Policy Broker, R0-R4 Risk Policy & Approval Tokens

- **Owners:** Tanisha Seal (`feat/tanisha-backend`) & Sanatan Jha | **Reviewer:** Akash Kumar
- **Date:** 2026-12-06
- **Status:** Accepted (Unit & Negative Tests Verified; Pending Combined Integration With Real Domain Adapters)

## Problem
Project AEGIS plans OS and codebase actions using small local LLMs (`4B`/`1.7B`) that can hallucinate tool names, suffer prompt injection from untrusted web/repo content, or drift in scope. Prompt instructions alone cannot serve as a security boundary (`OWASP AI Agent Security Cheat Sheet [S19]`, `MCP [S20]`, `[S38]`).

## Decision
Enforce all execution through a single deterministic code gate (`backend/aegis/tools/policy/broker.py`):
1. **Strict Tool & Arg Schema Registry (`registry.py`):** Reject unknown tools (`ErrorCode.UNSUPPORTED`) and unknown/invalid arguments (`ConfigDict(extra="forbid")`, `ErrorCode.INVALID_REQUEST`). Never accept model-generated recipes.
2. **Server-Owned Risk & Path Containment (`rules.py`):**
   - Resolve authoritative `BrokerRiskTier` (`R0`-`R4`) strictly from `ToolRegistry`; ignore `ActionRequest.risk` hints.
   - Always deny `R3` (arbitrary delete/admin/credentials) in MVP and `R4` (UAC/Defender bypass) permanently.
   - Canonicalize filesystem paths with `os.path.realpath()` (which resolves Windows symlinks and NTFS directory junctions on prefixes too) AND explicitly reject `..` traversal, shell metacharacters (`$(`, `` ` ``, `;`, `&&`, `||`), OS directories (`C:\Windows`), DB/WAL/SHM files, `.env`, `.git/`, `.ssh/`, and `tools/policy/`. Revalidate path containment right before calling `act()`.
   - Enforce `offline_only=True`: fail closed on non-loopback domains.
3. **Human One-Time Approvals (`approvals.py`):** Non-dry-run `R2` mutations require explicit `approve_once` bound to server-computed `ActionRequest.canonical_action_hash()`, `task_id`, `step_id`, `scope`, UTC `expires_at`, and single-use `nonce` stored and consumed transactionally inside SQLite (`UPDATE approval ... WHERE status='pending' AND consumed_at IS NULL`). Scope modification invalidates prior approvals immediately.
4. **Separate Read Verification & Redaction:** Every `R0`/`R1`/`R2` call ends with read-only `adapter.verify()`; secrets matching API keys, Bearer tokens, private keys, and credentials are scrubbed (`contracts/redaction.py`) before storage, events, or export.
5. **Local API Protection (`api/security.py`):** Server binds strictly to `127.0.0.1`, validates a random per-launch `X-AEGIS-Token` (never passed in query parameters), restricts CORS, and validates loopback `Origin` and `Sec-Fetch-Site`.

## Tradeoffs & Honest Security Boundaries
- Python-level checks protect application paths and catch junctions (`mklink /J` verified in `test_policy_broker.py`), **but do not constitute an OS kernel VM sandbox**; MVP must still run under a standard non-admin Windows account on synthetic fixtures / non-admin VM.
- Policy rules are under joint Tanisha + Sanatan review; authors may not approve policy changes alone.

## Revisit Trigger
- Immediately halt expansion and patch if any negative probe (`test_policy_broker.py` or Sanatan's 100-probe suite) permits an out-of-scope write, stale approval replay, or unapproved R2-R4 execution.
