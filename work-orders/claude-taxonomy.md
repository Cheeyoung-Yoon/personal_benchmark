# Claude lane: taxonomy, provenance, neutrality, and natural questions

Working directory: `/Users/de/orca/projects/personal benchmark`

## Objective

Implement the provider-neutral taxonomy council surface for the personal
benchmark described below. This is implementation work, not permission to run
taxonomy generation: the neutral brief must be approved by the user before any
Codex/Claude/Grok proposals are generated.

## Exclusive ownership

You may create or edit only:

- `src/personal_benchmark/taxonomy.py`
- `src/personal_benchmark/questions.py`
- `schemas/taxonomy.schema.json`
- `schemas/design-review.schema.json`
- `docs/neutral-taxonomy-brief.md`
- `docs/taxonomy-governance.md`
- `tests/test_taxonomy.py`
- `tests/test_questions.py`
- `reports/claude-implementation.md`

Do not edit any other file. Other agents are editing the repository concurrently.
Preserve existing changes; do not commit, push, delete, or run destructive commands.
You may use your own subagents when helpful.

## Required contract

Use only the Python standard library. You may import shared contracts from
`personal_benchmark.core` and errors from `personal_benchmark.errors`.

Implement dataclasses and deterministic JSON persistence for:

- neutral brief with its exact byte hash and schema hash;
- complete proposals by `codex`, `claude`, and `grok`, each isolated and bound to
  the identical brief hash;
- taxonomy domains/use-case families, including all 15 mandatory domains and at
  least three leaf use cases per domain at proposal validation time;
- exactly six cross-reviews (each proposal reviewed by the other two identities),
  with allowed `ReviewAction` values only and immutable author artifacts;
- deterministic mechanical merge based on normalized semantic cluster keys;
- acceptance when two proposers contribute an equivalent family, or when the
  sole proposal is accepted by both reviewers;
- unresolved high-severity vendor bias blocking freeze;
- persistent provenance, wording changes, dissent, human resolution, source
  brief hash, version, content hash, and freeze timestamp;
- minority-report retention, and a >45% sole-origin accepted-item bias warning;
- gap reports that require an identical gap brief for all three agents;
- audit gates for vendor/product names, provider syntax, vendor-favoring response
  style, chain-of-thought/persona-as-quality, model-specific context assumptions,
  missing artifact observables, domain/author overconcentration, missing hard,
  implementation, debugging, research, or architecture coverage, and prompts
  which require/encourage clarification or define asking questions as success;
- user approval as a mandatory freeze prerequisite.

Draft the neutral brief in `docs/neutral-taxonomy-brief.md`; it must contain the
15 mandatory domains, personal-work goals, required roles/modes/artifacts/language,
quality/speed/usage/reliability concepts, provider-independent capabilities,
solid/unsolid/shaky variants, and natural clarification as observational only.
It must exclude candidate models, provider/product names, judges, rubric authors,
provider-specific syntax, and expected winners. Label it clearly as awaiting user
approval and do not create proposals.

For natural questions, implement a frozen task-specific oracle router where
equivalent normalized questions receive equivalent answers, unknown questions get
a fixed no-additional-information response, exchanges are observational and carry
timing/usage, and no score/reward/penalty field exists.

## Validation

Run `python3 -m unittest tests.test_taxonomy tests.test_questions -v` with
`PYTHONPATH=src`. Tests must prove identical brief hashes, six cross-reviews,
review immutability, dissent persistence, high vendor-bias blocking, 45% warning,
and observational question routing.

## Deliverable

Write `reports/claude-implementation.md` summarizing files changed, test evidence,
decisions, risks, and unresolved blockers. In your final response give the same
short report.

