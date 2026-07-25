# Personal Benchmark

An extensible, provider-neutral benchmark harness with independently frozen
taxonomy, task, provider, and model registries. This repository implements only
the `DESIGN` and non-scored `SMOKE` phases; scoring, rubrics, pilots, judges,
real candidate runs, and leaderboards are deliberately phase-gated.

The Docker environment uses PostgreSQL with synthetic test fixtures only:
`docker compose run --rm test`. The CLI is available as
`python -m personal_benchmark` or `pbench` after an editable install. See
`docs/architecture.md` for the system boundary and
`docs/neutral-taxonomy-brief.md` for the proposed provider-neutral council brief.
