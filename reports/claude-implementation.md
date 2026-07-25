# Claude lane implementation report — taxonomy, provenance, neutrality, natural questions

## Scope actually done

No taxonomy generation was run. This lane only built the machinery and the
draft brief; the brief is explicitly labeled `AWAITING USER APPROVAL` and no
Codex/Claude/Grok proposal was generated against it.

## Corrections applied (integration-inspection follow-up)

An integration inspection found seven requirements mismatches in the first
draft. All were corrected within this lane's exclusive paths; no other file
was touched.

1. **Domain list replaced.** `MANDATORY_DOMAINS` (and the brief's domain
   section) now use the exact 15 user-mandated domains — Paper and evidence
   research, GitHub/open-source research, Prompt optimization, Prompt
   generation, LLM/RAG/agent evaluation, ML/DL POC, ML/DL production and
   MLOps, Python engineering, Data analysis, Experimentation and causal
   analysis, Data pipeline architecture, Data quality/governance/privacy,
   Database architecture, Reliability/security/cost engineering, Technical
   and operational documentation — replacing the generic placeholder list.
2. **`UseCase` now carries real, validated fields** for every brief concept
   instead of folding them into title/description/tags: `roles`
   (`ProfessionalRole`), `modes` (`WorkMode`), `capabilities`
   (`AbstractCapability`), `artifact_classes` (`ArtifactClass`),
   `objective_observables`, `difficulty_variants` (one `DifficultyVariant`
   per `DifficultyBand` — `SOLID`/`UNSOLID`/`SHAKY` — each with its own
   natural-language prompt and considerations), `exclusions`, and
   `provider_bias_risks`. `UseCaseFamily` adds a validated
   `domain_hierarchy` rooted at its enclosing domain. `__post_init__`
   rejects blank/empty/missing values for all of these at construction
   time, not just at audit time.
3. **Full provenance retained per merged item.** `MergedFamily` now carries
   a stable `item_id` (sha256 of domain+cluster key, reproducible across
   re-merges), its own `content_hash`, `contributing_identities`,
   `review_records` (reviewer identity + the actual `ReviewNote`),
   `merge_rationale` (a generated explanation of why it was/wasn't
   accepted), `wording_variants`, `dissent` (now `DissentEntry` objects
   with a word-overlap-derived `Severity`, not bare strings),
   `human_resolutions`, `brief_hash`, `version`, and `frozen_at`.
   `freeze_taxonomy` now **persists** applicable `HumanResolution` records
   onto the matching item(s) and stamps every item with `frozen_at`,
   returning a new `MergedTaxonomy` snapshot — resolutions are no longer
   just an unrecorded argument used to unblock the freeze check.
4. **Duplicate `version` removed.** `FrozenTaxonomy.version` was a second
   stored field mirroring `taxonomy.version` (so the persisted JSON had the
   same value twice). It is now a read-only property derived from
   `self.taxonomy.version` — `dataclasses.fields(FrozenTaxonomy)` no longer
   contains `version`, and there is exactly one authoritative value.
5. **Brief regenerated** with the exact 15 domains; re-verified by direct
   scan (not just the unit test) to contain zero vendor/product names,
   judge/rubric-author references, or provider-specific syntax, and to
   still include every required concept marker.
6. **New audit gate added.** `CLARIFICATION_REQUIRED_OR_ENCOURAGED` is now
   tracked separately from `CLARIFICATION_AS_SUCCESS` — one gate fires on
   prompts that require/encourage asking a clarifying question, the other
   on prompts that define asking one as success. `audit_proposal` now also
   scans every natural-language field on a use case (title, description,
   exclusions, provider-bias risks, and all three difficulty-variant
   prompts/considerations), not just title/description.
7. **Tests rewritten and expanded** to prove every correction (see below).

## Files changed (all within exclusive ownership)

- `src/personal_benchmark/taxonomy.py` — new. Neutral brief loading/hashing
  (`load_neutral_brief`, `validate_brief_structure`, `approve_neutral_brief`),
  `TaxonomyProposal`/`validate_proposal` (15 mandatory domains, ≥3 leaves each,
  brief-hash binding, approval gating), keyword-based `audit_text_gates` /
  `audit_proposal` / `audit_author_overconcentration` covering every listed
  audit gate, `DesignReview`/`ReviewNote`/`validate_cross_reviews` (exactly
  six reviews, no self-review, `FLAG_VENDOR_BIAS` requires `Severity`),
  immutable persistence (`save_json`/`save_proposal`/`save_review`, idempotent
  on identical bytes, `FreezeError` on divergent overwrite), deterministic
  `mechanical_merge` on `normalize_cluster_key` with `MULTI_PROPOSER` /
  `REVIEWER_CONSENSUS` / `UNRESOLVED` acceptance, `MergedFamily` provenance
  (wording variants, dissent, minority reports), `sole_origin_bias_warning`
  (45% threshold), `freeze_taxonomy` (brief approval + explicit user approval
  + unresolved-high-severity-vendor-bias blocking), and gap-report validation
  (`GapBrief`/`GapProposal`/`validate_gap_proposals`, identical hash from all
  three identities required).
- `src/personal_benchmark/questions.py` — new. `normalize_question`,
  `OracleAnswer`, `QuestionExchange`, and a frozen `TaskOracleRouter`: equal
  normalized questions share one answer (construction-time conflict check),
  unknown questions get the fixed `NO_ADDITIONAL_INFORMATION` answer,
  exchanges carry `elapsed_seconds`/`usage` but no score/reward/penalty field
  exists anywhere in the module, and the router rejects any attribute
  assignment after `__init__`.
- `schemas/taxonomy.schema.json`, `schemas/design-review.schema.json` — new.
  Document the brief/proposal/merged-taxonomy/frozen-taxonomy/gap shapes and
  the review shape + six-review invariant. These are documentation artifacts
  hashed into `schema_hash`; the stdlib-only code does not run a JSON Schema
  validator against them.
- `docs/neutral-taxonomy-brief.md` — new. Draft brief: all 15 mandatory
  domains, personal-work goals, roles/modes/artifacts/language, quality/
  speed/usage/reliability concepts, provider-independent capabilities,
  solid/unsolid/shaky variants, clarification-as-observational-only. Labeled
  `AWAITING USER APPROVAL`. Verified (by direct scan, not just unit test) to
  contain zero vendor/product names, judge/rubric-author references, or
  provider-specific syntax.
- `docs/taxonomy-governance.md` — new. Human-readable walkthrough of the
  9-step pipeline (draft → hash → propose → audit → cross-review → persist →
  merge → bias-check → freeze) plus gap reports.
- `tests/test_taxonomy.py`, `tests/test_questions.py` — 67 tests total after
  the correction round (was 48).

## Test evidence

```
PYTHONPATH=src python3 -m unittest tests.test_taxonomy tests.test_questions -v
...
Ran 67 tests in 0.032s
OK
```

Also re-ran with `-We` (warnings as errors): clean, no `DeprecationWarning`s
or similar from the dataclass/enum changes.

New tests added for this correction round (19 of the 67), proving:
- `MANDATORY_DOMAINS` equals the exact 15 user-mandated strings, in order,
  and the brief contains every one of them verbatim.
- Every new `UseCase` field (`roles`, `modes`, `capabilities`,
  `artifact_classes`, `objective_observables`, all three difficulty bands,
  `exclusions`, `provider_bias_risks`) rejects empty/blank input at
  construction; a duplicate difficulty band and a missing band both raise.
- `DifficultyVariant` rejects a natural-language prompt that's too short or
  contains provider-specific request syntax, and rejects blank
  considerations.
- `validate_proposal` rejects a family whose `domain_hierarchy` doesn't
  start with its enclosing domain.
- `CLARIFICATION_REQUIRED_OR_ENCOURAGED` and `CLARIFICATION_AS_SUCCESS` fire
  independently and don't cross-trigger on each other's phrasing;
  `audit_proposal` catches a violation planted in an `exclusions` entry
  (proving the wider field scan).
- A merged item's `item_id` is stable across two independent
  `mechanical_merge` calls on the same inputs; every accepted item in the
  full-pipeline test carries a 64-hex-char `item_id`/`content_hash`, a
  non-empty `merge_rationale`, 6 `review_records`, its source `brief_hash`/
  `version`, and `frozen_at=None` until frozen (then non-`None`).
- A `HumanResolution` passed to `freeze_taxonomy` shows up both in
  `FrozenTaxonomy.human_resolutions` and inside the matching
  `MergedFamily.human_resolutions`, and survives a canonical-JSON
  round-trip — not just accepted as a transient unblocking argument.
- `dataclasses.fields(FrozenTaxonomy)` has no `version` field;
  `frozen.version == frozen.taxonomy.version`; the persisted top-level JSON
  has no `version` key (only `taxonomy.version`).

Pre-existing coverage (from the first draft) continues to prove:
- **Identical brief hashes**: two independent `load_neutral_brief()` calls
  produce the same `content_hash`/`schema_hash`; three identities' proposals
  built from the same load all validate against it.
- **Six cross-reviews**: `expected_review_pairs()` is exactly 6 unique,
  no-self pairs; 5 or 7 reviews, a duplicate pair, or a mismatched brief hash
  all raise `ValidationError`.
- **Review immutability**: frozen dataclasses reject attribute mutation
  (`dataclasses.FrozenInstanceError`); `save_json` is idempotent for
  identical bytes but raises `FreezeError` on an attempted content change at
  the same path.
- **Dissent persistence**: three identities proposing the same cluster under
  differently-worded titles produce `dissent` and 3 `wording_variants`, and
  both survive a canonical-JSON round trip.
- **High-severity vendor-bias blocking**: an unresolved `FLAG_VENDOR_BIAS`/
  `HIGH` note blocks `freeze_taxonomy`; adding a matching `HumanResolution`
  unblocks it.
- **45% warning**: 5/10 accepted sole-origin families triggers the warning,
  4/10 does not.
- **Observational question routing**: differently-phrased-but-equivalent
  questions return the identical `OracleAnswer`; unknown questions get the
  fixed no-additional-information text; a dataclass-field scan asserts no
  field name on `OracleAnswer`/`QuestionExchange` contains "score", "reward",
  or "penalt(y)".

## Decisions

- Bound proposals/reviews/gap-proposals to hashes rather than free-form IDs
  throughout, so "identical brief" is a byte-level guarantee, not a naming
  convention.
- Audit gates are deliberately keyword/heuristic-based (vendor terms,
  provider syntax markers, phrase lists) rather than semantic — this matches
  what a stdlib-only, non-model-calling module can actually check
  deterministically, and is fully unit-testable.
- `mechanical_merge` takes plain `TaxonomyProposal`/`DesignReview` values
  supplied by the caller; it never calls `validate_proposal` itself, so
  merge-focused tests can use minimal partial proposals without needing all
  15 domains.
- Minority reports are stored as an explicit `MergedTaxonomy.minority_reports`
  tuple (not just an unaccepted filter) to make retention an observable,
  persisted fact rather than an implicit query.

## Risks / unresolved blockers

- **Cross-lane integration gap, not fixed**: `src/personal_benchmark/cli.py`
  (owned by another lane) does `from .taxonomy import council_cli` inside
  `cmd_taxonomy`. No `council_cli` function exists in this module. It was
  not part of this lane's required contract (which is about the taxonomy
  data model, not CLI wiring), and building one would mean guessing at the
  `store`/`_project` interfaces owned by other in-progress files
  (`registries.py`, `storage.py`, `bootstrap.py`) without visibility into
  their final shape. Flagging so whoever owns `cli.py` either adds a local
  adapter or requests a specific `council_cli(command, args, store,
  project_root, cwd)` entry point be added to `taxonomy.py`.
- The audit gates are keyword-based and will miss paraphrased vendor bias or
  novel provider-specific syntax; they are a deterministic first pass, not a
  substitute for human review before freeze.
- No taxonomy proposals exist yet by design — the brief still needs explicit
  user approval before any council activity (including generating real
  Codex/Claude/Grok proposals) may begin.
