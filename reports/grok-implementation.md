# Grok lane implementation report

**Scope:** provider boundary, task immutability, phase guards (DESIGN + SMOKE only)  
**Working directory:** `/Users/de/orca/projects/personal benchmark`  
**Constraint:** stdlib only; imports from `personal_benchmark.core` / `personal_benchmark.errors`

## Files changed (exclusive ownership)

| Path | Role |
|------|------|
| `src/personal_benchmark/providers.py` | `ProviderAdapter` ABC, structured-CLI + codex/claude/grok ACP configs, `FakeAdapter`, YAML subset loader, entry-point discovery, SHA-256 component hashes, wire audit, capability semantics, confined `ProviderRegistry` |
| `src/personal_benchmark/tasks.py` | Provider-free `Task` / variants / fixtures / oracle / validators / artifact contract; canonical JSON bytes; component hashes + Merkle root; freeze manifest + immutability verification |
| `src/personal_benchmark/phase.py` | `PhaseController` with DESIGN/SMOKE only; forbidden scored ops; non-scorable design/smoke records; seven-profile smoke budget + multi-campaign unlock |
| `schemas/provider.schema.json` | Declarative provider definition schema |
| `schemas/task.schema.json` | Provider-free task schema |
| `docs/provider-plugin-contract.md` | Plugin contract for external adapters |
| `tests/test_integrity.py` | Byte identity, mutation audit, capability, provider hash invariance, task freeze |
| `tests/test_phase.py` | Forbidden phases/ops, non-scoring isolation, smoke budget |
| `reports/grok-implementation.md` | This report |

No other files were modified. No commits or pushes.

## Test evidence

```text
PYTHONPATH=src python3.14 -m unittest tests.test_integrity tests.test_phase -v
Ran 52 tests in 0.006s
OK
```

Note: system `python3` is 3.9 (lacks `StrEnum`); project requires `>=3.12`. Tests were run with Homebrew `python3.14`.

### Coverage vs required proofs

| Requirement | Evidence |
|-------------|----------|
| Byte identity across two providers | `TestByteIdentityAcrossProviders` — codex↔claude and fake↔grok content hashes + message JSON equal |
| Mutation detection | `TestWireMutationDetection` — system inject, prompt rewrite, tool drop, context reduce, param mutate → `WireAuditError` / `RUN_INVALID_PROVIDER_MUTATION` |
| Capability semantics | `TestCapabilitySemantics` — quality 0, null timing/usage pre-exec, preserved post-partial, no skip/N/A/infra reclass |
| Provider-addition hash invariance | `TestProviderAdditionHashInvariance` — task + taxonomy hashes unchanged after registering four providers |
| Task freeze | `TestTaskFreezeAndImmutability` — freeze, verify, tamper detection, no post-freeze add |
| Forbidden phases | `TestPhasePermissions` / `TestForbiddenOperations` — RUBRIC/PILOT/BENCHMARK blocked; rubric/candidate/judge/score/pilot/audit/leaderboard raise `PhaseError` |
| Non-scoring isolation | `TestNonScoringIsolation` — design/smoke `scorable=False`; scoring insert rejected even if adversarially marked scorable |
| Smoke budget | `TestSmokeBudgetBoundary` — 7 profiles one each; duplicate/eighth blocked; new explicit campaign required |

## Adversarial findings (caught by design + tests)

1. **Substring-preserving prompt rewrite** — early audit accepted `[rewritten] <original>` because original was still a substring. Fixed to require **exact** non-system message content equality.
2. **Scoring ledger lie** — mapping with `scorable=True` but `kind=design` still rejected (kind/phase gates, not only the flag).
3. **Provider registry confinement** — definitions persist only under the provider root; task Merkle root verified unchanged after multi-provider registration.
4. **Rubric leakage path** — `ensure_no_rubric_in_request` blocks rubric/success/oracle keys on `CanonicalRequest.task_parameters` and messages; task→request path does not attach oracle body.
5. **Budget exhaustion bypass** — only a **new distinctly identified campaign** restores budget; same campaign cannot accept an eighth call or duplicate profile.

## Risks

- **YAML subset is conservative** — not full YAML 1.1/1.2; complex anchors, multiline `|`/`>` blocks, and flow styles are unsupported. JSON is the portable interchange form.
- **CLI adapters do not invoke real processes by default** — codex/claude/grok templates are declarative; smoke execution wiring to subprocess is future work (still phase-gated).
- **Entry-point discovery depends on package install** — editable install / metadata required for third-party plugins to appear.
- **Concurrent agents** — taxonomy/CLI modules owned by other lanes; integration surfaces (`cli.py`, taxonomy bind) are not in this ownership set.
- **Python version** — harness needs 3.12+ (`StrEnum`, modern typing); default macOS CLT `python3` may be 3.9.

## Blockers

- None for this lane’s contract and unit tests.
- External: user approval of neutral taxonomy brief (Claude lane) before real proposals; real provider smoke calls need credentials and a future executor path under SMOKE budget.

## Design decisions (brief)

- `ProviderAdapter.run` is the only high-level entry: capability pre-check → translate → wire audit → execute. Rubric parameters are absent by signature.
- Capability mismatch always returns `CapabilityFailure` with fixed status/quality; never remapped.
- Smoke default campaign id `smoke-initial` is created lazily on first `record_smoke` if none active; additional campaigns require explicit `create_smoke_campaign`.
- Task `rubric_ref` is an opaque optional id only; oracle stays off the provider wire.
