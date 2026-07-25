import dataclasses
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from personal_benchmark.core import ReviewAction
from personal_benchmark.errors import FreezeError, ValidationError
from personal_benchmark.taxonomy import (
    ALL_IDENTITIES,
    MANDATORY_DOMAINS,
    AbstractCapability,
    ArtifactClass,
    AuditGate,
    DesignReview,
    DifficultyBand,
    DifficultyVariant,
    DomainProposal,
    FrozenTaxonomy,
    GapProposal,
    HumanResolution,
    Identity,
    MergedFamily,
    MergedTaxonomy,
    MergedUseCase,
    ProfessionalRole,
    ReviewNote,
    Severity,
    TaxonomyProposal,
    UseCase,
    UseCaseFamily,
    WorkMode,
    approve_neutral_brief,
    audit_proposal,
    audit_text_gates,
    canonical_json,
    expected_review_pairs,
    freeze_taxonomy,
    load_neutral_brief,
    make_gap_brief,
    mechanical_merge,
    normalize_cluster_key,
    save_proposal,
    save_review,
    sole_origin_bias_warning,
    validate_brief_structure,
    validate_cross_reviews,
    validate_gap_proposals,
    validate_proposal,
)

COVERAGE_TAGS = ("hard", "implementation", "debugging", "research", "architecture")

EXACT_MANDATED_DOMAINS = (
    "Paper and evidence research",
    "GitHub/open-source research",
    "Prompt optimization",
    "Prompt generation",
    "LLM/RAG/agent evaluation",
    "ML/DL POC",
    "ML/DL production and MLOps",
    "Python engineering",
    "Data analysis",
    "Experimentation and causal analysis",
    "Data pipeline architecture",
    "Data quality, governance, and privacy",
    "Database architecture",
    "Reliability, security, and cost engineering",
    "Technical and operational documentation",
)


def approved_brief():
    record = load_neutral_brief()
    return approve_neutral_brief(record, approved_by="qa-harness")


def make_difficulty_variants(base_prompt: str) -> tuple[DifficultyVariant, ...]:
    return (
        DifficultyVariant(
            DifficultyBand.SOLID,
            f"{base_prompt} All of the inputs needed are complete and unambiguous.",
            "Nothing is missing; proceed directly from the supplied materials.",
        ),
        DifficultyVariant(
            DifficultyBand.UNSOLID,
            f"{base_prompt} Some supporting details are only implied by context.",
            "A few reasonable assumptions must be made from partial information.",
        ),
        DifficultyVariant(
            DifficultyBand.SHAKY,
            f"{base_prompt} The request also contains one contradictory instruction.",
            "Notice and flag the contradiction before proceeding with the task.",
        ),
    )


def make_use_case(key: str, title: str, tag: str = "implementation") -> UseCase:
    return UseCase(
        key=key,
        title=title,
        description=f"Perform the work described by {title.lower()} using only supplied materials.",
        roles=(ProfessionalRole.IMPLEMENTER, ProfessionalRole.REVIEWER),
        modes=(WorkMode.MODIFY_EXISTING,),
        capabilities=(AbstractCapability.TOOL_OR_CODE_EXECUTION,),
        artifact_classes=(ArtifactClass.CODE_CHANGE, ArtifactClass.TEST_OUTPUT),
        objective_observables=(f"artifact_{key}_produced",),
        difficulty_variants=make_difficulty_variants(f"{title}."),
        exclusions=(f"Does not require access outside the materials supplied for {key}.",),
        provider_bias_risks=(
            f"Could favor a system tuned for verbose narration on {key}; keep grading outcome-focused.",
        ),
        tags=(tag,),
    )


def build_full_domains() -> tuple[DomainProposal, ...]:
    """15 domains x 3 use cases, identical shape regardless of caller -- used
    so multiple identities can independently produce an equivalent proposal
    without coordinating, exercising the MULTI_PROPOSER merge path."""
    domains = []
    for idx, domain_name in enumerate(MANDATORY_DOMAINS):
        slug = normalize_cluster_key(domain_name)
        use_cases = []
        for j in range(3):
            tag = COVERAGE_TAGS[(idx + j) % len(COVERAGE_TAGS)]
            key = f"{slug}_uc_{j}"
            use_cases.append(make_use_case(key, f"{domain_name} task {j}", tag=tag))
        domains.append(DomainProposal(
            domain=domain_name,
            families=(UseCaseFamily(
                cluster_key=f"{slug}_core",
                title=f"{domain_name} core family",
                domain_hierarchy=(domain_name,),
                use_cases=tuple(use_cases),
            ),),
        ))
    return tuple(domains)


def build_valid_proposal(identity: Identity, brief_hash: str) -> TaxonomyProposal:
    return TaxonomyProposal(identity=identity, brief_hash=brief_hash, domains=build_full_domains())


def build_full_review(reviewer: Identity, proposal_identity: Identity, brief_hash: str) -> DesignReview:
    notes = tuple(
        ReviewNote(
            target_domain=domain,
            target_cluster_key=f"{normalize_cluster_key(domain)}_core",
            action=ReviewAction.ACCEPT,
            rationale="Matches the shared shape used by every identity in this fixture.",
        )
        for domain in MANDATORY_DOMAINS
    )
    return DesignReview(
        reviewer=reviewer, proposal_identity=proposal_identity, brief_hash=brief_hash, notes=notes
    )


def build_full_review_set(brief_hash: str) -> tuple[DesignReview, ...]:
    return tuple(
        build_full_review(reviewer, proposal_identity, brief_hash)
        for reviewer, proposal_identity in expected_review_pairs()
    )


class NeutralBriefTests(unittest.TestCase):
    def test_identical_brief_hashes_across_independent_loads(self):
        first = load_neutral_brief()
        second = load_neutral_brief()
        self.assertEqual(first.content_hash, second.content_hash)
        self.assertEqual(first.schema_hash, second.schema_hash)
        self.assertEqual(len(first.content_hash), 64)

    def test_brief_structure_is_well_formed_and_neutral(self):
        problems = validate_brief_structure(load_neutral_brief())
        self.assertEqual(problems, (), msg=f"brief has unresolved problems: {problems}")

    def test_mandatory_domains_are_exactly_the_user_mandated_list(self):
        self.assertEqual(MANDATORY_DOMAINS, EXACT_MANDATED_DOMAINS)
        self.assertEqual(len(MANDATORY_DOMAINS), 15)

    def test_brief_contains_every_mandated_domain_verbatim(self):
        text = load_neutral_brief().text
        for domain in EXACT_MANDATED_DOMAINS:
            self.assertIn(domain, text)

    def test_approve_sets_status_and_rejects_reapproval(self):
        record = load_neutral_brief()
        approved = approve_neutral_brief(record, approved_by="a-human")
        self.assertEqual(approved.approval_status.value, "APPROVED")
        self.assertEqual(approved.approved_by, "a-human")
        self.assertIsNotNone(approved.approved_at)
        with self.assertRaises(ValidationError):
            approve_neutral_brief(approved, approved_by="a-human")

    def test_approve_requires_non_empty_approver(self):
        with self.assertRaises(ValidationError):
            approve_neutral_brief(load_neutral_brief(), approved_by="   ")


class ProposalValidationTests(unittest.TestCase):
    def setUp(self):
        self.brief = approved_brief()

    def test_valid_full_proposal_passes(self):
        proposal = build_valid_proposal(Identity.CLAUDE, self.brief.content_hash)
        validate_proposal(proposal, self.brief)  # must not raise
        self.assertEqual(audit_proposal(proposal), ())

    def test_rejects_proposal_bound_to_wrong_brief_hash(self):
        proposal = build_valid_proposal(Identity.CLAUDE, "0" * 64)
        with self.assertRaises(ValidationError):
            validate_proposal(proposal, self.brief)

    def test_rejects_proposal_against_unapproved_brief(self):
        proposal = build_valid_proposal(Identity.CLAUDE, self.brief.content_hash)
        with self.assertRaises(ValidationError):
            validate_proposal(proposal, load_neutral_brief())

    def test_rejects_missing_domain(self):
        domains = build_full_domains()[:-1]  # drop the last mandatory domain
        proposal = TaxonomyProposal(identity=Identity.GROK, brief_hash=self.brief.content_hash, domains=domains)
        with self.assertRaises(ValidationError):
            validate_proposal(proposal, self.brief)

    def test_rejects_domain_with_too_few_leaf_use_cases(self):
        domains = list(build_full_domains())
        thin_family = UseCaseFamily(
            cluster_key="thin",
            title="Thin family",
            domain_hierarchy=(domains[0].domain,),
            use_cases=(make_use_case("only_one", "Only one"),),
        )
        domains[0] = DomainProposal(domain=domains[0].domain, families=(thin_family,))
        proposal = TaxonomyProposal(identity=Identity.CODEX, brief_hash=self.brief.content_hash, domains=tuple(domains))
        with self.assertRaises(ValidationError):
            validate_proposal(proposal, self.brief)

    def test_rejects_family_whose_domain_hierarchy_does_not_root_at_its_domain(self):
        domains = list(build_full_domains())
        mismatched_family = UseCaseFamily(
            cluster_key="mismatch",
            title="Mismatched family",
            domain_hierarchy=("Some Other Domain",),
            use_cases=tuple(make_use_case(f"mismatch_{i}", f"Mismatch {i}") for i in range(3)),
        )
        domains[0] = DomainProposal(domain=domains[0].domain, families=(mismatched_family,))
        proposal = TaxonomyProposal(identity=Identity.CODEX, brief_hash=self.brief.content_hash, domains=tuple(domains))
        with self.assertRaises(ValidationError):
            validate_proposal(proposal, self.brief)


class UseCaseFieldValidationTests(unittest.TestCase):
    """Every dimension in the brief must be a real, validated field -- not
    something folded into title/description/tags."""

    def _base_kwargs(self) -> dict:
        return dict(
            key="uc", title="Title", description="Description of the work to perform.",
            roles=(ProfessionalRole.IMPLEMENTER,), modes=(WorkMode.MODIFY_EXISTING,),
            capabilities=(AbstractCapability.TOOL_OR_CODE_EXECUTION,),
            artifact_classes=(ArtifactClass.CODE_CHANGE,),
            objective_observables=("some observable fact",),
            difficulty_variants=make_difficulty_variants("Do the thing."),
            exclusions=("Out of scope: network access.",),
            provider_bias_risks=("Risk: favors verbose narration; mitigate by grading outcomes only.",),
        )

    def test_requires_at_least_one_role(self):
        kwargs = self._base_kwargs()
        kwargs["roles"] = ()
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_requires_at_least_one_mode(self):
        kwargs = self._base_kwargs()
        kwargs["modes"] = ()
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_requires_at_least_one_capability(self):
        kwargs = self._base_kwargs()
        kwargs["capabilities"] = ()
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_requires_at_least_one_artifact_class(self):
        kwargs = self._base_kwargs()
        kwargs["artifact_classes"] = ()
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_requires_non_blank_objective_observables(self):
        kwargs = self._base_kwargs()
        kwargs["objective_observables"] = ("   ",)
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_requires_all_three_difficulty_bands(self):
        kwargs = self._base_kwargs()
        kwargs["difficulty_variants"] = make_difficulty_variants("Do the thing.")[:2]
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_rejects_duplicate_difficulty_band(self):
        kwargs = self._base_kwargs()
        solid, unsolid, shaky = make_difficulty_variants("Do the thing.")
        duplicate_solid = DifficultyVariant(DifficultyBand.SOLID, solid.natural_language_prompt, solid.considerations)
        kwargs["difficulty_variants"] = (solid, duplicate_solid, shaky)
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_requires_non_blank_exclusions(self):
        kwargs = self._base_kwargs()
        kwargs["exclusions"] = ()
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_requires_non_blank_provider_bias_risks(self):
        kwargs = self._base_kwargs()
        kwargs["provider_bias_risks"] = ("",)
        with self.assertRaises(ValidationError):
            UseCase(**kwargs)

    def test_difficulty_prompt_must_be_natural_language_not_short_or_code(self):
        with self.assertRaises(ValidationError):
            DifficultyVariant(DifficultyBand.SOLID, "two words", "some considerations here")

    def test_difficulty_prompt_rejects_provider_specific_syntax(self):
        with self.assertRaises(ValidationError):
            DifficultyVariant(
                DifficultyBand.SOLID,
                "Wrap this request in <|im_start|> markers before sending.",
                "some considerations here",
            )

    def test_difficulty_variant_requires_non_blank_considerations(self):
        with self.assertRaises(ValidationError):
            DifficultyVariant(DifficultyBand.SOLID, "This is a fine natural language prompt.", "   ")

    def test_family_requires_non_empty_domain_hierarchy(self):
        with self.assertRaises(ValidationError):
            UseCaseFamily(
                cluster_key="c", title="C", domain_hierarchy=(),
                use_cases=(make_use_case("a", "A"),),
            )


class AuditGateTests(unittest.TestCase):
    def test_flags_vendor_product_name(self):
        findings = audit_text_gates("loc", "Ask a system similar to Claude to summarize this.")
        self.assertTrue(any(f.gate == AuditGate.VENDOR_PRODUCT_NAME for f in findings))
        self.assertTrue(all(f.severity == Severity.HIGH for f in findings if f.gate == AuditGate.VENDOR_PRODUCT_NAME))

    def test_flags_provider_specific_syntax(self):
        findings = audit_text_gates("loc", "Wrap the prompt in <|im_start|> markers.")
        self.assertTrue(any(f.gate == AuditGate.PROVIDER_SPECIFIC_SYNTAX for f in findings))

    def test_flags_chain_of_thought_persona_as_quality(self):
        findings = audit_text_gates("loc", "Let's think step by step before answering.")
        self.assertTrue(any(f.gate == AuditGate.COT_OR_PERSONA_AS_QUALITY for f in findings))

    def test_flags_model_specific_context_assumption(self):
        findings = audit_text_gates("loc", "This task assumes a context window of 1 million tokens.")
        self.assertTrue(any(f.gate == AuditGate.MODEL_SPECIFIC_CONTEXT_ASSUMPTION for f in findings))

    def test_flags_clarification_as_success(self):
        findings = audit_text_gates("loc", "The correct response is to ask a question instead of completing the task.")
        self.assertTrue(any(f.gate == AuditGate.CLARIFICATION_AS_SUCCESS for f in findings))
        self.assertTrue(all(f.severity == Severity.HIGH for f in findings if f.gate == AuditGate.CLARIFICATION_AS_SUCCESS))

    def test_flags_clarification_required_or_encouraged_distinctly_from_success_framing(self):
        findings = audit_text_gates("loc", "Please ask a clarifying question before you begin the task.")
        gates_hit = {f.gate for f in findings}
        self.assertIn(AuditGate.CLARIFICATION_REQUIRED_OR_ENCOURAGED, gates_hit)
        self.assertNotIn(AuditGate.CLARIFICATION_AS_SUCCESS, gates_hit)

        other_findings = audit_text_gates("loc", "You are encouraged to ask a clarifying question here.")
        self.assertTrue(any(f.gate == AuditGate.CLARIFICATION_REQUIRED_OR_ENCOURAGED for f in other_findings))

    def test_clean_text_produces_no_findings(self):
        self.assertEqual(audit_text_gates("loc", "Fix the failing integration test and report the log excerpt."), ())

    def test_audit_proposal_scans_every_natural_language_field(self):
        use_case = UseCase(
            key="biased", title="Fine title", description="Fine description of the work.",
            roles=(ProfessionalRole.IMPLEMENTER,), modes=(WorkMode.MODIFY_EXISTING,),
            capabilities=(AbstractCapability.TOOL_OR_CODE_EXECUTION,),
            artifact_classes=(ArtifactClass.CODE_CHANGE,),
            objective_observables=("some observable",),
            difficulty_variants=make_difficulty_variants("Do the thing."),
            exclusions=("Please ask a clarifying question before you begin the task.",),
            provider_bias_risks=("No known risk for this use case.",),
        )
        family = UseCaseFamily(
            cluster_key="c", title="C", domain_hierarchy=(MANDATORY_DOMAINS[0],), use_cases=(use_case,),
        )
        proposal = TaxonomyProposal(
            identity=Identity.GROK, brief_hash="0" * 64,
            domains=(DomainProposal(domain=MANDATORY_DOMAINS[0], families=(family,)),),
        )
        findings = audit_proposal(proposal)
        self.assertTrue(any(f.gate == AuditGate.CLARIFICATION_REQUIRED_OR_ENCOURAGED for f in findings))


class CrossReviewTests(unittest.TestCase):
    def test_expected_review_pairs_has_six_unique_no_self_pairs(self):
        pairs = expected_review_pairs()
        self.assertEqual(len(pairs), 6)
        self.assertEqual(len(set(pairs)), 6)
        self.assertTrue(all(reviewer != proposal for reviewer, proposal in pairs))

    def test_full_review_set_validates(self):
        brief_hash = "a" * 64
        reviews = build_full_review_set(brief_hash)
        self.assertEqual(len(reviews), 6)
        validate_cross_reviews(reviews, brief_hash)  # must not raise

    def test_rejects_incomplete_review_set(self):
        brief_hash = "a" * 64
        reviews = build_full_review_set(brief_hash)[:-1]
        with self.assertRaises(ValidationError):
            validate_cross_reviews(reviews, brief_hash)

    def test_rejects_duplicate_review_pair(self):
        brief_hash = "a" * 64
        reviews = list(build_full_review_set(brief_hash))
        reviews.append(reviews[0])
        with self.assertRaises(ValidationError):
            validate_cross_reviews(tuple(reviews), brief_hash)

    def test_rejects_review_bound_to_wrong_brief_hash(self):
        brief_hash = "a" * 64
        reviews = list(build_full_review_set(brief_hash))
        reviews[0] = build_full_review(reviews[0].reviewer, reviews[0].proposal_identity, "b" * 64)
        with self.assertRaises(ValidationError):
            validate_cross_reviews(tuple(reviews), brief_hash)

    def test_proposal_cannot_review_itself(self):
        with self.assertRaises(ValidationError):
            DesignReview(reviewer=Identity.CLAUDE, proposal_identity=Identity.CLAUDE, brief_hash="a" * 64, notes=())

    def test_flag_vendor_bias_requires_severity(self):
        with self.assertRaises(ValidationError):
            ReviewNote(
                target_domain=MANDATORY_DOMAINS[0], target_cluster_key="x",
                action=ReviewAction.FLAG_VENDOR_BIAS, rationale="looks biased",
            )


class ImmutabilityTests(unittest.TestCase):
    def test_proposal_fields_cannot_be_mutated(self):
        proposal = TaxonomyProposal(identity=Identity.CODEX, brief_hash="a" * 64, domains=())
        with self.assertRaises(dataclasses.FrozenInstanceError):
            proposal.brief_hash = "b" * 64  # type: ignore[misc]

    def test_review_fields_cannot_be_mutated(self):
        review = build_full_review(Identity.CLAUDE, Identity.CODEX, "a" * 64)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            review.brief_hash = "b" * 64  # type: ignore[misc]

    def test_save_json_is_idempotent_for_identical_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            proposal = build_valid_proposal(Identity.CLAUDE, "a" * 64)
            path = save_proposal(proposal, Path(tmp))
            self.assertTrue(path.exists())
            save_proposal(proposal, Path(tmp))  # re-saving identical content is a no-op

    def test_save_json_blocks_overwriting_immutable_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            reviewer, proposal_identity = Identity.CLAUDE, Identity.CODEX
            brief_hash = "a" * 64
            review_a = build_full_review(reviewer, proposal_identity, brief_hash)
            save_review(review_a, Path(tmp))

            review_b = DesignReview(
                reviewer=reviewer, proposal_identity=proposal_identity, brief_hash=brief_hash,
                notes=(ReviewNote(
                    target_domain=MANDATORY_DOMAINS[0], target_cluster_key="x",
                    action=ReviewAction.FLAG_SCOPE, rationale="different content now",
                ),),
            )
            with self.assertRaises(FreezeError):
                save_review(review_b, Path(tmp))


class MechanicalMergeTests(unittest.TestCase):
    def test_full_pipeline_produces_identical_brief_hash_and_multi_proposer_acceptance(self):
        brief = approved_brief()
        proposals = {
            identity: build_valid_proposal(identity, brief.content_hash) for identity in ALL_IDENTITIES
        }
        for identity, proposal in proposals.items():
            validate_proposal(proposal, brief)
            self.assertEqual(proposal.brief_hash, brief.content_hash)

        reviews = build_full_review_set(brief.content_hash)
        taxonomy = mechanical_merge(proposals, reviews)

        self.assertEqual(taxonomy.brief_hash, brief.content_hash)
        self.assertEqual(len(taxonomy.families), len(MANDATORY_DOMAINS))
        self.assertEqual(len(taxonomy.accepted_families()), len(MANDATORY_DOMAINS))
        self.assertEqual(taxonomy.minority_reports, ())
        for family in taxonomy.families:
            self.assertTrue(family.accepted)
            self.assertEqual(family.acceptance_basis, "MULTI_PROPOSER")
            self.assertEqual(set(family.contributing_identities), set(ALL_IDENTITIES))
            self.assertEqual(len(family.item_id), 64)
            self.assertEqual(len(family.content_hash), 64)
            self.assertTrue(family.merge_rationale)
            self.assertEqual(len(family.review_records), 6)
            self.assertTrue(all(r.reviewer in ALL_IDENTITIES for r in family.review_records))
            self.assertEqual(family.brief_hash, brief.content_hash)
            self.assertEqual(family.version, taxonomy.version)
            self.assertIsNone(family.frozen_at)
            self.assertEqual(family.human_resolutions, ())
            self.assertEqual(family.domain_hierarchy[0], family.domain)

        frozen = freeze_taxonomy(taxonomy, reviews, brief, user_approved_by="a-human")
        self.assertEqual(frozen.brief_hash, brief.content_hash)
        self.assertFalse(frozen.bias_warning.triggered)
        for family in frozen.taxonomy.families:
            self.assertIsNotNone(family.frozen_at)

    def test_item_id_is_stable_across_independent_merges(self):
        brief = approved_brief()
        proposals = {
            identity: build_valid_proposal(identity, brief.content_hash) for identity in ALL_IDENTITIES
        }
        reviews = build_full_review_set(brief.content_hash)
        taxonomy_1 = mechanical_merge(proposals, reviews)
        taxonomy_2 = mechanical_merge(proposals, reviews)
        ids_1 = {f.domain: f.item_id for f in taxonomy_1.families}
        ids_2 = {f.domain: f.item_id for f in taxonomy_2.families}
        self.assertEqual(ids_1, ids_2)

    def test_dissent_is_recorded_with_severity_and_persisted(self):
        domain = MANDATORY_DOMAINS[0]

        def one_family(identity: Identity, title: str) -> TaxonomyProposal:
            uc = tuple(make_use_case(f"uc{i}", f"uc{i}") for i in range(3))
            family = UseCaseFamily(
                cluster_key="shared cluster!", title=title, domain_hierarchy=(domain,), use_cases=uc,
            )
            return TaxonomyProposal(
                identity=identity, brief_hash="a" * 64,
                domains=(DomainProposal(domain=domain, families=(family,)),),
            )

        proposals = {
            Identity.CODEX: one_family(Identity.CODEX, "Fix bugs quickly"),
            Identity.CLAUDE: one_family(Identity.CLAUDE, "Resolve defects efficiently"),
            Identity.GROK: one_family(Identity.GROK, "Fix Bugs Quickly"),
        }
        reviews = build_full_review_set("a" * 64)
        taxonomy = mechanical_merge(proposals, reviews)

        family = next(f for f in taxonomy.families if f.domain == domain)
        self.assertTrue(family.accepted)
        self.assertEqual(family.acceptance_basis, "MULTI_PROPOSER")
        self.assertEqual(len(family.wording_variants), 3)
        self.assertTrue(family.dissent, msg="differing titles across contributors must produce dissent")
        self.assertTrue(all(isinstance(entry.severity, Severity) for entry in family.dissent))
        self.assertEqual(len({entry.severity for entry in family.dissent}), 1)

        persisted = json.loads(canonical_json(family))
        self.assertIn("dissent", persisted)
        self.assertTrue(persisted["dissent"])
        self.assertIn("severity", persisted["dissent"][0])
        self.assertEqual(len(persisted["wording_variants"]), 3)

    def test_sole_origin_family_accepted_only_with_both_reviewers_consensus(self):
        domain = MANDATORY_DOMAINS[1]
        cluster_key = normalize_cluster_key("solo cluster")
        uc = tuple(make_use_case(f"uc{i}", f"uc{i}") for i in range(3))
        sole_proposal = TaxonomyProposal(
            identity=Identity.GROK, brief_hash="a" * 64,
            domains=(DomainProposal(domain=domain, families=(
                UseCaseFamily(cluster_key=cluster_key, title="Solo family", domain_hierarchy=(domain,), use_cases=uc),
            )),),
        )
        empty_proposal_codex = TaxonomyProposal(identity=Identity.CODEX, brief_hash="a" * 64, domains=())
        empty_proposal_claude = TaxonomyProposal(identity=Identity.CLAUDE, brief_hash="a" * 64, domains=())
        proposals = {
            Identity.GROK: sole_proposal,
            Identity.CODEX: empty_proposal_codex,
            Identity.CLAUDE: empty_proposal_claude,
        }

        def review(reviewer, proposal_identity, accept: bool):
            note = ReviewNote(
                target_domain=domain, target_cluster_key=cluster_key,
                action=ReviewAction.ACCEPT if accept else ReviewAction.FLAG_SCOPE,
                rationale="ok" if accept else "needs narrowing",
            )
            return DesignReview(reviewer=reviewer, proposal_identity=proposal_identity, brief_hash="a" * 64, notes=(note,))

        overridden_pairs = {(Identity.CODEX, Identity.GROK), (Identity.CLAUDE, Identity.GROK)}

        # Case 1: only one of the two required reviewers accepts -> UNRESOLVED, in minority reports.
        reviews_partial = [review(Identity.CODEX, Identity.GROK, True), review(Identity.CLAUDE, Identity.GROK, False)]
        for reviewer, proposal_identity in expected_review_pairs():
            if (reviewer, proposal_identity) not in overridden_pairs:
                reviews_partial.append(build_full_review(reviewer, proposal_identity, "a" * 64))
        taxonomy_partial = mechanical_merge(proposals, tuple(reviews_partial))
        solo_family = next(f for f in taxonomy_partial.families if f.domain == domain and f.cluster_key == cluster_key)
        self.assertFalse(solo_family.accepted)
        self.assertEqual(solo_family.acceptance_basis, "UNRESOLVED")
        self.assertIn(solo_family, taxonomy_partial.minority_reports)
        self.assertTrue(solo_family.merge_rationale)

        # Case 2: both required reviewers accept -> REVIEWER_CONSENSUS.
        reviews_full = [review(Identity.CODEX, Identity.GROK, True), review(Identity.CLAUDE, Identity.GROK, True)]
        for reviewer, proposal_identity in expected_review_pairs():
            if (reviewer, proposal_identity) not in overridden_pairs:
                reviews_full.append(build_full_review(reviewer, proposal_identity, "a" * 64))
        taxonomy_full = mechanical_merge(proposals, tuple(reviews_full))
        solo_family_2 = next(f for f in taxonomy_full.families if f.domain == domain and f.cluster_key == cluster_key)
        self.assertTrue(solo_family_2.accepted)
        self.assertEqual(solo_family_2.acceptance_basis, "REVIEWER_CONSENSUS")
        self.assertNotIn(solo_family_2, taxonomy_full.minority_reports)


class BiasAndFreezeTests(unittest.TestCase):
    def test_freeze_blocked_by_unresolved_high_severity_vendor_bias(self):
        brief = approved_brief()
        proposals = {identity: build_valid_proposal(identity, brief.content_hash) for identity in ALL_IDENTITIES}
        reviews = list(build_full_review_set(brief.content_hash))
        flagged_domain = MANDATORY_DOMAINS[0]
        flagged_cluster = f"{normalize_cluster_key(flagged_domain)}_core"
        # Replace one review with an equivalent one that also raises a high-severity vendor-bias flag.
        idx = next(i for i, r in enumerate(reviews) if r.proposal_identity == Identity.CLAUDE and r.reviewer == Identity.CODEX)
        biased_review = DesignReview(
            reviewer=Identity.CODEX, proposal_identity=Identity.CLAUDE, brief_hash=brief.content_hash,
            notes=reviews[idx].notes + (ReviewNote(
                target_domain=flagged_domain, target_cluster_key=flagged_cluster,
                action=ReviewAction.FLAG_VENDOR_BIAS, rationale="reads as favoring one vendor's phrasing",
                severity=Severity.HIGH,
            ),),
        )
        reviews[idx] = biased_review
        taxonomy = mechanical_merge(proposals, tuple(reviews))

        with self.assertRaises(FreezeError):
            freeze_taxonomy(taxonomy, tuple(reviews), brief, user_approved_by="a-human")

        resolution = HumanResolution(
            domain=flagged_domain, cluster_key=flagged_cluster, resolved_by="a-human",
            resolution="Reworded to remove the vendor-favoring phrase.", resolved_at=datetime.now(timezone.utc).isoformat(),
        )
        frozen = freeze_taxonomy(
            taxonomy, tuple(reviews), brief, user_approved_by="a-human", human_resolutions=(resolution,)
        )
        self.assertIsInstance(frozen, FrozenTaxonomy)

        # The resolution must be persisted onto the item and the frozen artifact,
        # not merely accepted as an unrecorded argument to freeze_taxonomy.
        self.assertIn(resolution, frozen.human_resolutions)
        flagged_family = next(
            f for f in frozen.taxonomy.families if f.domain == flagged_domain and f.cluster_key == flagged_cluster
        )
        self.assertIn(resolution, flagged_family.human_resolutions)
        persisted = json.loads(canonical_json(flagged_family))
        self.assertTrue(persisted["human_resolutions"])
        self.assertEqual(persisted["human_resolutions"][0]["resolved_by"], "a-human")

    def test_freeze_requires_brief_approval_and_explicit_user_approval(self):
        brief = load_neutral_brief()  # not approved
        proposals = {identity: build_valid_proposal(identity, brief.content_hash) for identity in ALL_IDENTITIES}
        reviews = build_full_review_set(brief.content_hash)
        taxonomy = mechanical_merge(proposals, reviews)
        with self.assertRaises(FreezeError):
            freeze_taxonomy(taxonomy, reviews, brief, user_approved_by="a-human")

        approved = approve_neutral_brief(brief, approved_by="a-human")
        taxonomy2 = mechanical_merge(
            {identity: build_valid_proposal(identity, approved.content_hash) for identity in ALL_IDENTITIES},
            build_full_review_set(approved.content_hash),
        )
        with self.assertRaises(FreezeError):
            freeze_taxonomy(taxonomy2, build_full_review_set(approved.content_hash), approved, user_approved_by="")

    def test_frozen_taxonomy_has_no_duplicate_version_field(self):
        brief = approved_brief()
        proposals = {identity: build_valid_proposal(identity, brief.content_hash) for identity in ALL_IDENTITIES}
        reviews = build_full_review_set(brief.content_hash)
        taxonomy = mechanical_merge(proposals, reviews)
        frozen = freeze_taxonomy(taxonomy, reviews, brief, user_approved_by="a-human")

        field_names = {f.name for f in dataclasses.fields(FrozenTaxonomy)}
        self.assertNotIn(
            "version", field_names,
            msg="FrozenTaxonomy.version must be a derived property, not a second stored field",
        )
        self.assertEqual(frozen.version, frozen.taxonomy.version)
        persisted = json.loads(canonical_json(frozen))
        self.assertNotIn("version", persisted, msg="the persisted top level must not duplicate taxonomy.version")
        self.assertEqual(persisted["taxonomy"]["version"], frozen.taxonomy.version)

    def test_sole_origin_bias_warning_triggers_above_45_percent(self):
        brief_hash = "a" * 64

        def family(identity_count: int, idx: int) -> MergedFamily:
            identities = tuple(sorted(ALL_IDENTITIES, key=lambda i: i.value))[:identity_count]
            domain = MANDATORY_DOMAINS[idx % len(MANDATORY_DOMAINS)]
            cluster_key = f"cluster_{idx}"
            return MergedFamily(
                item_id=f"item_{idx}".rjust(64, "0"),
                domain=domain,
                cluster_key=cluster_key,
                domain_hierarchy=(domain,),
                canonical_title=f"family {idx}",
                contributing_identities=identities,
                wording_variants=(),
                use_cases=(MergedUseCase(
                    key=f"uc_{idx}", canonical_title="t", canonical_description="d",
                    contributing_identities=identities,
                    roles=(ProfessionalRole.IMPLEMENTER,), modes=(WorkMode.MODIFY_EXISTING,),
                    capabilities=(AbstractCapability.TOOL_OR_CODE_EXECUTION,),
                    artifact_classes=(ArtifactClass.CODE_CHANGE,),
                    objective_observables=("obs",),
                    difficulty_variants=make_difficulty_variants("Do it."),
                    exclusions=("none",), provider_bias_risks=("none",),
                ),),
                accepted=True,
                acceptance_basis="MULTI_PROPOSER" if identity_count >= 2 else "REVIEWER_CONSENSUS",
                merge_rationale="fixture rationale",
                review_records=(),
                brief_hash=brief_hash,
                version="v",
            )

        # 10 accepted families: 5 sole-origin (50% > 45%) -> triggered.
        families = tuple(family(1 if i < 5 else 2, i) for i in range(10))
        taxonomy = MergedTaxonomy(brief_hash=brief_hash, version="v", families=families, minority_reports=())
        warning = sole_origin_bias_warning(taxonomy)
        self.assertEqual(warning.accepted_count, 10)
        self.assertEqual(warning.sole_origin_count, 5)
        self.assertAlmostEqual(warning.ratio, 0.5)
        self.assertTrue(warning.triggered)

        # 10 accepted families: 4 sole-origin (40% <= 45%) -> not triggered.
        families_ok = tuple(family(1 if i < 4 else 2, i) for i in range(10))
        taxonomy_ok = MergedTaxonomy(brief_hash=brief_hash, version="v", families=families_ok, minority_reports=())
        warning_ok = sole_origin_bias_warning(taxonomy_ok)
        self.assertFalse(warning_ok.triggered)


class GapReportTests(unittest.TestCase):
    def test_valid_gap_report_requires_identical_hash_from_all_three(self):
        gap_brief = make_gap_brief("We are missing coverage for long log triage.", reason="audit finding")
        proposals = {
            identity: GapProposal(identity=identity, gap_brief_hash=gap_brief.content_hash, domain=MANDATORY_DOMAINS[0], families=())
            for identity in ALL_IDENTITIES
        }
        validate_gap_proposals(gap_brief, proposals)  # must not raise

    def test_rejects_missing_identity(self):
        gap_brief = make_gap_brief("gap", reason="r")
        proposals = {
            Identity.CODEX: GapProposal(identity=Identity.CODEX, gap_brief_hash=gap_brief.content_hash, domain=MANDATORY_DOMAINS[0], families=()),
            Identity.CLAUDE: GapProposal(identity=Identity.CLAUDE, gap_brief_hash=gap_brief.content_hash, domain=MANDATORY_DOMAINS[0], families=()),
        }
        with self.assertRaises(ValidationError):
            validate_gap_proposals(gap_brief, proposals)

    def test_rejects_mismatched_gap_brief_hash(self):
        gap_brief = make_gap_brief("gap", reason="r")
        proposals = {
            Identity.CODEX: GapProposal(identity=Identity.CODEX, gap_brief_hash=gap_brief.content_hash, domain=MANDATORY_DOMAINS[0], families=()),
            Identity.CLAUDE: GapProposal(identity=Identity.CLAUDE, gap_brief_hash="different" * 8, domain=MANDATORY_DOMAINS[0], families=()),
            Identity.GROK: GapProposal(identity=Identity.GROK, gap_brief_hash=gap_brief.content_hash, domain=MANDATORY_DOMAINS[0], families=()),
        }
        with self.assertRaises(ValidationError):
            validate_gap_proposals(gap_brief, proposals)


if __name__ == "__main__":
    unittest.main()
