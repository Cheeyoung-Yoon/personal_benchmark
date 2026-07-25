# Taxonomy Council Governance

This document describes the process implemented by
`personal_benchmark.taxonomy`. It is a process description for humans; it
is not itself hashed, bound, or validated by code the way the neutral
brief is.

## Actors

Three isolated proposer identities participate: `codex`, `claude`, and
`grok` (`personal_benchmark.taxonomy.Identity`). "Isolated" means each
identity drafts its taxonomy proposal without seeing the other two
proposals — only the approved neutral brief is shared context.

## Pipeline

1. **Draft the neutral brief.** `docs/neutral-taxonomy-brief.md` is
   authored and labeled `AWAITING USER APPROVAL`. Nothing downstream may
   proceed until a human calls
   `personal_benchmark.taxonomy.approve_neutral_brief` against it.
2. **Load and hash.** `load_neutral_brief()` reads the brief's exact bytes
   and produces `content_hash` (sha256 of the brief file) and
   `schema_hash` (sha256 of `schemas/taxonomy.schema.json`). Because the
   hash is computed from raw bytes, any edit — even whitespace — produces
   a new hash and invalidates prior approval.
3. **Propose.** Each of the three identities produces a
   `TaxonomyProposal` bound to that exact `content_hash`
   (`validate_proposal` rejects proposals bound to any other hash, or
   proposals submitted before the brief is approved). Each proposal must
   cover all 15 mandatory domains with at least 3 leaf use cases per
   domain, and each family must declare a `domain_hierarchy` rooted at its
   enclosing domain. A leaf use case (`UseCase`) is more than a
   title/description/tags triple — construction itself validates that it
   declares: at least one `ProfessionalRole`, at least one `WorkMode`, at
   least one `AbstractCapability`, at least one `ArtifactClass`, at least
   one non-blank `objective_observables` entry, exactly one
   `DifficultyVariant` per `DifficultyBand` (`SOLID`/`UNSOLID`/`SHAKY`,
   each with its own plain-language prompt and considerations), at least
   one non-blank `exclusions` entry, and at least one non-blank
   `provider_bias_risks` entry.
4. **Audit.** `audit_proposal` runs keyword-based gates over every
   proposal (title, description, exclusions, provider-bias risks, and all
   three difficulty-variant prompts/considerations): vendor/product
   names, provider-specific request syntax, vendor-favoring response
   style, chain-of-thought/persona-as-quality framing, model-specific
   context-window assumptions, missing objective observables per use
   case, domain overconcentration within one proposal, missing coverage
   of hard/implementation/debugging/research/architecture use cases, and
   prompts that either *require or encourage* asking a clarifying
   question (`CLARIFICATION_REQUIRED_OR_ENCOURAGED`) or *define* asking
   one as success (`CLARIFICATION_AS_SUCCESS`) — these are tracked as two
   distinct gates.
5. **Cross-review.** Exactly six `DesignReview` objects must exist for one
   brief hash: every identity reviews the other two identities' proposals
   exactly once (`expected_review_pairs`, enforced by
   `validate_cross_reviews`). A proposal cannot review itself. Review
   notes use only the `ReviewAction` values already defined in
   `personal_benchmark.core` — `ACCEPT`, the `FLAG_*` family, and the
   `PROPOSE_*` family. A `FLAG_VENDOR_BIAS` note must declare a
   `Severity`.
6. **Persist immutably.** `save_proposal` / `save_review` write canonical
   JSON via `save_json`, which is idempotent for byte-identical content
   but raises `FreezeError` if asked to overwrite an existing artifact
   with different content — proposals and reviews are immutable once
   authored.
7. **Mechanically merge.** `mechanical_merge` groups each domain's
   families by `normalize_cluster_key` (lowercased, punctuation-stripped,
   whitespace-collapsed). A family is **accepted** when:
   - two or more identities independently proposed an equivalent family
     (`MULTI_PROPOSER`), or
   - the family is sole-origin, but both *other* identities recorded an
     `ACCEPT` review note against that exact domain/cluster key
     (`REVIEWER_CONSENSUS`).

   Anything else is retained, unaccepted, as a **minority report**
   (`MergedTaxonomy.minority_reports`) rather than silently dropped.
   Differing titles across contributors for the same cluster are kept as
   `wording_variants` and surfaced as `dissent` (each `DissentEntry`
   carries a word-overlap-derived `Severity`, not just the raw wording).

   Every resulting `MergedFamily` is a self-contained audit record: a
   stable `item_id` (sha256 of `domain` + `cluster_key`, so re-merging the
   same inputs reproduces the same id), its own `content_hash`, the full
   `contributing_identities`, every `ReviewRecord` (reviewer identity +
   note) that targeted it, a human-readable `merge_rationale` explaining
   *why* it was accepted or not, and the `brief_hash`/`version` it was
   merged under, so the item is traceable on its own without needing its
   parent `MergedTaxonomy`.
8. **Bias checks.**
   - `unresolved_high_severity_vendor_bias` finds every
     `FLAG_VENDOR_BIAS` review note at `Severity.HIGH`. Any such note
     without a matching `HumanResolution` blocks `freeze_taxonomy`.
   - `sole_origin_bias_warning` computes the share of *accepted* families
     that are sole-origin. A ratio above 45% is a warning (not a freeze
     blocker on its own) surfaced on the frozen artifact.
   - `audit_author_overconcentration` flags any one identity
     contributing to more than 60% of accepted families.
9. **Freeze.** `freeze_taxonomy` requires: the brief is `APPROVED`; an
   explicit, non-empty `user_approved_by`; the merged taxonomy is bound
   to that same brief hash; and no unresolved high-severity vendor-bias
   flag remains. Any `HumanResolution` passed in is not just a transient
   freeze argument: `freeze_taxonomy` stamps the matching `MergedFamily`
   (by `domain`/`cluster_key`) with its applicable resolutions and a
   `frozen_at` timestamp, and returns a *new* `MergedTaxonomy` snapshot
   with those stamped items — so resolutions and the freeze moment are
   part of the persisted record, not side information. The resulting
   `FrozenTaxonomy` carries that snapshot's `content_hash`, the source
   `brief_hash` and `schema_hash`, `approved_by`, `frozen_at`, the
   consolidated `human_resolutions`, and the computed `BiasWarning`.
   `FrozenTaxonomy.version` is a read-only property mirroring
   `taxonomy.version` — it is not a second stored field, so there is only
   one authoritative version value per frozen artifact.

## Gap reports

If coverage is later found lacking (for example, an audit gate above
fires after the fact), a `GapBrief` is drafted the same way the neutral
brief was: as a single byte-identical document. `validate_gap_proposals`
requires all three identities to submit a `GapProposal` bound to that
identical `gap_brief_hash` — a gap report from only one or two identities
is rejected outright.

## What this module will not do

`personal_benchmark.taxonomy` never calls a model, a provider, or a
network endpoint, and it does not decide when proposals should be
generated. Every `TaxonomyProposal`, `DesignReview`, `HumanResolution`,
and approval call in this pipeline is supplied by the caller. Running
this module against real proposer output is a decision for whoever
operates the council, gated first on the human approval described in
step 1.
