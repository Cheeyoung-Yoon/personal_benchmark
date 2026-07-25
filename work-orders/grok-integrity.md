# Grok lane: provider boundary, task immutability, and phase guards

Working directory: `/Users/de/orca/projects/personal benchmark`

## Objective

Implement the adversarial provider/task integrity boundary for a provider-neutral
personal benchmark. This phase permits design operations and exactly one
non-scored smoke call per each of seven initial model profiles. It forbids all
scored benchmark activity.

## Exclusive ownership

You may create or edit only:

- `src/personal_benchmark/providers.py`
- `src/personal_benchmark/tasks.py`
- `src/personal_benchmark/phase.py`
- `schemas/provider.schema.json`
- `schemas/task.schema.json`
- `docs/provider-plugin-contract.md`
- `tests/test_integrity.py`
- `tests/test_phase.py`
- `reports/grok-implementation.md`

Do not edit any other file. Other agents are editing the repository concurrently.
Preserve existing changes; do not commit, push, delete, or run destructive commands.
You may use your own subagents when helpful.

## Required contract

Use only the Python standard library. Import shared objects from
`personal_benchmark.core` and errors from `personal_benchmark.errors`.

Providers:

- `ProviderAdapter` ABC receives an opaque `CanonicalRequest` and cannot receive
  rubric/success criteria. It exposes authentication probing, model resolution,
  capability declaration, request translation/execution, and normalized telemetry.
- Load provider definitions from a conservative YAML subset without PyYAML (JSON
  is valid input; support simple mappings/lists/scalars needed by examples).
- Discover external adapters through `importlib.metadata.entry_points()` group
  `personal_benchmark.providers`.
- Provide declarative structured-CLI adapter plus concrete `codex`, `claude`, and
  `grok` ACP adapter configurations, and a deterministic fake adapter.
- Canonical SHA-256 hashes cover messages, tools, parameters, fixture manifest,
  and expected artifact contract before translation. A post-translation audit
  detects added system instructions, prompt rewrites, removed tools, reduced
  context, or task-content-dependent parameter mutation and returns/raises
  `RUN_INVALID_PROVIDER_MUTATION` / `WireAuditError`.
- Provider additions are confined to a provider registry directory and cannot
  mutate taxonomy or task registries.
- Capability mismatch is always `TASK_FAIL_CAPABILITY`, quality 0, affects
  reliability, uses null timing/usage before execution, preserves actual timing
  and usage after partial execution, and cannot be reclassified as skip/N/A/infra.

Tasks:

- Provider-free task dataclasses for canonical prompts, solid/unsolid/shaky
  variants, fixtures, oracle answers, capabilities, artifact contract, validators,
  and optional future rubric reference.
- Stable canonical JSON bytes, component hashes, and a Merkle root.
- Freeze manifest and immutability verification; provider/model registration must
  leave task/taxonomy hash unchanged.

Phase:

- Explicit `DESIGN`, `SMOKE`, `RUBRIC`, `PILOT`, `BENCHMARK` state, but only the
  first two are permitted now.
- rubric finalization, candidate runs, judge runs, scores, pilot, audit scoring,
  and leaderboard commands raise `PhaseError` in this release.
- Design and smoke records are non-scorable and cannot be inserted into scoring.
- Smoke campaign budget has seven unique initial profiles (`sol`, `terra`, `luna`,
  `opus`, `sonnet`, `haiku`, `grok-4.5`), one call each. Duplicate/eighth call is
  blocked unless a distinctly identified new campaign is explicitly created.

## Validation

Run `python3 -m unittest tests.test_integrity tests.test_phase -v` with
`PYTHONPATH=src`. Tests must prove byte identity across two providers, mutation
detection, capability semantics, provider-addition hash invariance, task freeze,
forbidden phases, non-scoring isolation, and the smoke budget boundary.

## Deliverable

Write `reports/grok-implementation.md` summarizing files changed, test evidence,
adversarial findings, risks, and blockers. In your final response give the same
short report.

