# Architecture and phase boundary

The project keeps taxonomy, concrete tasks, providers, and model profiles in
four independent registries. A campaign is the only object that joins frozen
task IDs to model-profile IDs. Provider or model registration snapshots the
taxonomy and task hashes before and after the write, so an extension cannot
silently change benchmark content.

```text
taxonomy registry ──→ frozen task registry
                            │
provider registry ──→ model profiles ──→ campaign plan
                            │
                            ├─ design storage (never scored)
                            └─ smoke storage  (never scored)
```

The shipped release permits only `DESIGN` and `SMOKE`. Public commands for
rubrics, candidate execution, judging, scoring audits, pilots, and leaderboards
raise `PhaseError`. The PostgreSQL schema separately prevents smoke rows from having
a quality score, being scorable, or becoming leaderboard eligible.

Docker is the integration source of truth and all verification rows are
synthetic. A lightweight SQLite backend remains available for local CLI use,
but no external dataset is fetched or copied into either backend.

Canonical requests are hashed before provider translation. Their messages,
tools, task parameters, fixture manifest, and artifact contract are separately
hashed and checked again after translation. A capability mismatch is a task
failure with zero quality and reliability impact; it is never a skip or an
infrastructure error.

Taxonomy council transcripts are design data outside candidate/scoring tables.
No design opinion is imported by future scoring code. The neutral brief must be
approved by the user before any of the three isolated proposals is generated.
