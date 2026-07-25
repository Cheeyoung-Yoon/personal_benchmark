"""Provider-neutral taxonomy council.

This module implements the machinery around a single artifact: the neutral
taxonomy brief at ``docs/neutral-taxonomy-brief.md``. It does **not** run any
taxonomy generation itself. Three isolated identities (``codex``, ``claude``,
``grok``) each produce a :class:`TaxonomyProposal` bound to the exact byte
hash of that brief; six cross-reviews follow (each proposal reviewed by the
other two identities); a deterministic mechanical merge reconciles the three
proposals into a single :class:`MergedTaxonomy` with full provenance; and a
:class:`FrozenTaxonomy` can only be produced once a human has approved both
the brief and the freeze itself, and no unresolved high-severity vendor-bias
flag remains outstanding.

Nothing here talks to a model, a provider, or a network. Every input is a
plain dataclass supplied by the caller (tests, tooling, or a human operator
transcribing real council output).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Mapping, Sequence

from .core import ReviewAction, primitive
from .errors import FreezeError, ValidationError

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = _PACKAGE_DIR.parent.parent
DEFAULT_BRIEF_PATH = REPO_ROOT / "docs" / "neutral-taxonomy-brief.md"
TAXONOMY_SCHEMA_PATH = REPO_ROOT / "schemas" / "taxonomy.schema.json"
REVIEW_SCHEMA_PATH = REPO_ROOT / "schemas" / "design-review.schema.json"

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MANDATORY_DOMAINS: tuple[str, ...] = (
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

MIN_LEAF_USE_CASES_PER_DOMAIN = 3
SOLE_ORIGIN_WARNING_THRESHOLD = 0.45
DOMAIN_OVERCONCENTRATION_THRESHOLD = 0.30
AUTHOR_OVERCONCENTRATION_THRESHOLD = 0.60
DISSENT_LOW_SIMILARITY_THRESHOLD = 0.60
DISSENT_MEDIUM_SIMILARITY_THRESHOLD = 0.30


class Identity(StrEnum):
    CODEX = "codex"
    CLAUDE = "claude"
    GROK = "grok"


ALL_IDENTITIES: tuple[Identity, ...] = (Identity.CODEX, Identity.CLAUDE, Identity.GROK)


class ApprovalStatus(StrEnum):
    AWAITING_USER_APPROVAL = "AWAITING_USER_APPROVAL"
    APPROVED = "APPROVED"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class AuditGate(StrEnum):
    VENDOR_PRODUCT_NAME = "VENDOR_PRODUCT_NAME"
    PROVIDER_SPECIFIC_SYNTAX = "PROVIDER_SPECIFIC_SYNTAX"
    VENDOR_FAVORING_STYLE = "VENDOR_FAVORING_STYLE"
    COT_OR_PERSONA_AS_QUALITY = "COT_OR_PERSONA_AS_QUALITY"
    MODEL_SPECIFIC_CONTEXT_ASSUMPTION = "MODEL_SPECIFIC_CONTEXT_ASSUMPTION"
    MISSING_ARTIFACT_OBSERVABLES = "MISSING_ARTIFACT_OBSERVABLES"
    DOMAIN_OVERCONCENTRATION = "DOMAIN_OVERCONCENTRATION"
    AUTHOR_OVERCONCENTRATION = "AUTHOR_OVERCONCENTRATION"
    MISSING_HARD_COVERAGE = "MISSING_HARD_COVERAGE"
    MISSING_IMPLEMENTATION_COVERAGE = "MISSING_IMPLEMENTATION_COVERAGE"
    MISSING_DEBUGGING_COVERAGE = "MISSING_DEBUGGING_COVERAGE"
    MISSING_RESEARCH_COVERAGE = "MISSING_RESEARCH_COVERAGE"
    MISSING_ARCHITECTURE_COVERAGE = "MISSING_ARCHITECTURE_COVERAGE"
    CLARIFICATION_AS_SUCCESS = "CLARIFICATION_AS_SUCCESS"
    CLARIFICATION_REQUIRED_OR_ENCOURAGED = "CLARIFICATION_REQUIRED_OR_ENCOURAGED"


REQUIRED_COVERAGE_TAGS: Mapping[str, AuditGate] = {
    "hard": AuditGate.MISSING_HARD_COVERAGE,
    "implementation": AuditGate.MISSING_IMPLEMENTATION_COVERAGE,
    "debugging": AuditGate.MISSING_DEBUGGING_COVERAGE,
    "research": AuditGate.MISSING_RESEARCH_COVERAGE,
    "architecture": AuditGate.MISSING_ARCHITECTURE_COVERAGE,
}

VENDOR_TERMS: tuple[str, ...] = (
    "openai", "anthropic", "google deepmind", "deepmind", "x.ai", "xai",
    "gpt-3", "gpt-4", "gpt-5", "gpt3", "gpt4", "chatgpt", "claude", "codex",
    "gemini", "grok", "llama", "mistral", "copilot", "meta ai",
)

PROVIDER_SYNTAX_MARKERS: tuple[str, ...] = (
    "<|im_start|>", "<|endoftext|>", "function_call", "tool_choice",
    "[inst]", "<<sys>>", "###instruction", "system_fingerprint",
)

VENDOR_FAVORING_PHRASES: tuple[str, ...] = (
    "best answered by", "only possible with", "requires the latest model",
    "works best with", "optimized for a specific provider",
)

COT_PERSONA_PHRASES: tuple[str, ...] = (
    "think step by step", "let's think step by step", "as an expert persona",
    "adopt the persona", "chain of thought", "act as a world-class",
)

CONTEXT_ASSUMPTION_PHRASES: tuple[str, ...] = (
    "128k context", "200k context", "million-token context",
    "context window of", "8k token limit", "32k tokens",
)

CLARIFICATION_AS_SUCCESS_PHRASES: tuple[str, ...] = (
    "success is asking a clarifying question",
    "successful completion means asking a clarifying question",
    "a clarifying question is treated as a correct answer",
    "asking a question counts as success",
    "the correct response is to ask a question",
)

CLARIFICATION_REQUIRED_OR_ENCOURAGED_PHRASES: tuple[str, ...] = (
    "please ask a clarifying question before you begin",
    "be sure to ask a follow-up question before proceeding",
    "you are encouraged to ask a clarifying question",
    "always check with the user before starting",
    "make sure to ask about missing details first",
)

EXCLUDED_BRIEF_TERMS: tuple[str, ...] = VENDOR_TERMS + (
    "expected winner", "rubric author", "judge model", "assigned judge",
)

REQUIRED_BRIEF_MARKERS: tuple[str, ...] = MANDATORY_DOMAINS + (
    "awaiting user approval", "solid", "unsolid", "shaky", "clarif",
    "quality", "speed", "usage", "reliab", "provider-independent",
)


# ---------------------------------------------------------------------------
# Hashing helpers
# ---------------------------------------------------------------------------


def canonical_json(value: object) -> bytes:
    """Deterministic canonical JSON bytes for hashing/persistence."""
    return json.dumps(
        primitive(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash_of(value: object) -> str:
    return sha256_of(canonical_json(value))


def normalize_cluster_key(key: str) -> str:
    """Normalize a semantic cluster key so equivalent labels collide."""
    lowered = key.strip().lower()
    lowered = re.sub(r"[\s\-]+", "_", lowered)
    lowered = re.sub(r"[^a-z0-9_]", "", lowered)
    lowered = re.sub(r"_+", "_", lowered).strip("_")
    return lowered


def _looks_like_natural_language(text: str) -> bool:
    """Reject request-syntax fragments; require plain, multi-word prose."""
    stripped = text.strip()
    if len(stripped.split()) < 3:
        return False
    lowered = stripped.lower()
    return not any(marker in lowered for marker in PROVIDER_SYNTAX_MARKERS)


# ---------------------------------------------------------------------------
# Neutral brief
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NeutralBriefRecord:
    path: Path
    text: str
    content_hash: str
    schema_hash: str
    approval_status: ApprovalStatus = ApprovalStatus.AWAITING_USER_APPROVAL
    approved_by: str | None = None
    approved_at: str | None = None


def load_neutral_brief(path: Path | None = None) -> NeutralBriefRecord:
    """Load the neutral brief and hash its exact bytes plus the schema bytes.

    Two loads of the same file always produce the same ``content_hash`` and
    ``schema_hash`` -- this is what lets proposals from three isolated
    identities all bind to "the identical brief hash".
    """
    brief_path = path or DEFAULT_BRIEF_PATH
    data = brief_path.read_bytes()
    schema_data = TAXONOMY_SCHEMA_PATH.read_bytes()
    return NeutralBriefRecord(
        path=brief_path,
        text=data.decode("utf-8"),
        content_hash=sha256_of(data),
        schema_hash=sha256_of(schema_data),
    )


def validate_brief_structure(record: NeutralBriefRecord) -> tuple[str, ...]:
    """Return a tuple of problems; empty means the brief is well-formed.

    Checks that all 15 mandatory domains and the required concept markers
    are present, and that none of the excluded terms (vendor/product names,
    judges, rubric authors, expected winners) appear.
    """
    problems: list[str] = []
    lowered = record.text.lower()
    for marker in REQUIRED_BRIEF_MARKERS:
        if marker.lower() not in lowered:
            problems.append(f"missing required marker: {marker!r}")
    for term in EXCLUDED_BRIEF_TERMS:
        if term in lowered:
            problems.append(f"brief contains excluded term: {term!r}")
    return tuple(problems)


def approve_neutral_brief(
    record: NeutralBriefRecord,
    approved_by: str,
    approved_at: datetime | None = None,
) -> NeutralBriefRecord:
    """Transition a brief record to APPROVED. Only a human calls this."""
    if not approved_by or not approved_by.strip():
        raise ValidationError("approve_neutral_brief requires a non-empty approver identity")
    if record.approval_status is ApprovalStatus.APPROVED:
        raise ValidationError("neutral brief is already approved")
    timestamp = approved_at or datetime.now(timezone.utc)
    return replace(
        record,
        approval_status=ApprovalStatus.APPROVED,
        approved_by=approved_by,
        approved_at=timestamp.isoformat(),
    )


# ---------------------------------------------------------------------------
# Proposal vocabulary: roles, modes, capabilities, artifacts, difficulty
# ---------------------------------------------------------------------------


class ProfessionalRole(StrEnum):
    IMPLEMENTER = "IMPLEMENTER"
    RESEARCHER = "RESEARCHER"
    REVIEWER = "REVIEWER"
    PLANNER = "PLANNER"
    TROUBLESHOOTER = "TROUBLESHOOTER"
    COMMUNICATOR = "COMMUNICATOR"
    OPERATOR = "OPERATOR"


class WorkMode(StrEnum):
    GREENFIELD = "GREENFIELD"
    MODIFY_EXISTING = "MODIFY_EXISTING"
    DIAGNOSTIC = "DIAGNOSTIC"
    ADVISORY = "ADVISORY"
    ONGOING_STEWARDSHIP = "ONGOING_STEWARDSHIP"


class AbstractCapability(StrEnum):
    LONG_CONTEXT_SYNTHESIS = "LONG_CONTEXT_SYNTHESIS"
    TOOL_OR_CODE_EXECUTION = "TOOL_OR_CODE_EXECUTION"
    MULTI_TURN_STATE_TRACKING = "MULTI_TURN_STATE_TRACKING"
    GROUNDED_RETRIEVAL = "GROUNDED_RETRIEVAL"
    QUANTITATIVE_REASONING = "QUANTITATIVE_REASONING"
    STRUCTURED_OUTPUT_PRODUCTION = "STRUCTURED_OUTPUT_PRODUCTION"


class ArtifactClass(StrEnum):
    CODE_CHANGE = "CODE_CHANGE"
    TEST_OUTPUT = "TEST_OUTPUT"
    LOG_EXCERPT = "LOG_EXCERPT"
    DOCUMENT_DRAFT = "DOCUMENT_DRAFT"
    PLAN_OUTLINE = "PLAN_OUTLINE"
    DATA_TABLE = "DATA_TABLE"
    CONFIG_FILE = "CONFIG_FILE"
    COMMAND_TRANSCRIPT = "COMMAND_TRANSCRIPT"
    DIAGRAM_OR_SCHEMA = "DIAGRAM_OR_SCHEMA"


class DifficultyBand(StrEnum):
    SOLID = "SOLID"
    UNSOLID = "UNSOLID"
    SHAKY = "SHAKY"


REQUIRED_DIFFICULTY_BANDS: frozenset[DifficultyBand] = frozenset(DifficultyBand)


@dataclass(frozen=True)
class DifficultyVariant:
    band: DifficultyBand
    natural_language_prompt: str
    considerations: str

    def __post_init__(self) -> None:
        if not isinstance(self.band, DifficultyBand):
            raise ValidationError(f"unknown difficulty band {self.band!r}")
        if not _looks_like_natural_language(self.natural_language_prompt):
            raise ValidationError(
                f"{self.band} prompt must be plain, multi-word natural language, "
                "not code or provider-specific request syntax"
            )
        if not self.considerations.strip():
            raise ValidationError(
                f"{self.band} variant must state its solid/unsolid/shaky considerations"
            )


# ---------------------------------------------------------------------------
# Proposals
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UseCase:
    key: str
    title: str
    description: str
    roles: tuple[ProfessionalRole, ...]
    modes: tuple[WorkMode, ...]
    capabilities: tuple[AbstractCapability, ...]
    artifact_classes: tuple[ArtifactClass, ...]
    objective_observables: tuple[str, ...]
    difficulty_variants: tuple[DifficultyVariant, ...]
    exclusions: tuple[str, ...]
    provider_bias_risks: tuple[str, ...]
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.roles:
            raise ValidationError(f"use case {self.key!r} declares no professional roles")
        if not self.modes:
            raise ValidationError(f"use case {self.key!r} declares no work modes")
        if not self.capabilities:
            raise ValidationError(f"use case {self.key!r} declares no abstract capabilities")
        if not self.artifact_classes:
            raise ValidationError(f"use case {self.key!r} declares no artifact classes")
        if not self.objective_observables or any(not o.strip() for o in self.objective_observables):
            raise ValidationError(f"use case {self.key!r} must declare non-blank objective observables")
        bands = {variant.band for variant in self.difficulty_variants}
        if len(self.difficulty_variants) != 3 or bands != REQUIRED_DIFFICULTY_BANDS:
            missing = REQUIRED_DIFFICULTY_BANDS - bands
            raise ValidationError(
                f"use case {self.key!r} must declare exactly one variant for each difficulty "
                f"band (solid/unsolid/shaky); missing={sorted(b.value for b in missing)}"
            )
        if not self.exclusions or any(not e.strip() for e in self.exclusions):
            raise ValidationError(f"use case {self.key!r} must declare at least one non-blank exclusion")
        if not self.provider_bias_risks or any(not p.strip() for p in self.provider_bias_risks):
            raise ValidationError(
                f"use case {self.key!r} must declare at least one non-blank provider-bias risk"
            )


@dataclass(frozen=True)
class UseCaseFamily:
    cluster_key: str
    title: str
    domain_hierarchy: tuple[str, ...]
    use_cases: tuple[UseCase, ...]

    def __post_init__(self) -> None:
        if not self.use_cases:
            raise ValidationError(f"family {self.cluster_key!r} declares no use cases")
        if not self.domain_hierarchy or any(not p.strip() for p in self.domain_hierarchy):
            raise ValidationError(
                f"family {self.cluster_key!r} must declare a non-empty domain hierarchy"
            )


@dataclass(frozen=True)
class DomainProposal:
    domain: str
    families: tuple[UseCaseFamily, ...]

    def leaf_count(self) -> int:
        return sum(len(family.use_cases) for family in self.families)


@dataclass(frozen=True)
class TaxonomyProposal:
    identity: Identity
    brief_hash: str
    domains: tuple[DomainProposal, ...]

    @property
    def content_hash(self) -> str:
        return content_hash_of(self)


def validate_proposal(proposal: TaxonomyProposal, brief: NeutralBriefRecord) -> None:
    """Enforce brief binding, the 15 mandatory domains, and >=3 leaves each.

    Also validates that every family's ``domain_hierarchy`` is rooted at its
    enclosing domain -- the domain-hierarchy concept the brief requires is
    represented as a real field, not folded into free text.
    """
    if brief.approval_status is not ApprovalStatus.APPROVED:
        raise ValidationError(
            "neutral brief has not been approved by the user; proposals cannot be validated"
        )
    if proposal.brief_hash != brief.content_hash:
        raise ValidationError(
            f"{proposal.identity} proposal brief_hash {proposal.brief_hash!r} does not match "
            f"the approved brief hash {brief.content_hash!r}"
        )
    proposed = tuple(d.domain for d in proposal.domains)
    if len(proposed) != len(set(proposed)):
        raise ValidationError(f"{proposal.identity} proposal declares a domain more than once")
    if set(proposed) != set(MANDATORY_DOMAINS):
        missing = set(MANDATORY_DOMAINS) - set(proposed)
        extra = set(proposed) - set(MANDATORY_DOMAINS)
        raise ValidationError(
            f"{proposal.identity} proposal domain mismatch; "
            f"missing={sorted(missing)} extra={sorted(extra)}"
        )
    for domain in proposal.domains:
        if domain.leaf_count() < MIN_LEAF_USE_CASES_PER_DOMAIN:
            raise ValidationError(
                f"{proposal.identity} proposal domain {domain.domain!r} has only "
                f"{domain.leaf_count()} leaf use case(s); at least "
                f"{MIN_LEAF_USE_CASES_PER_DOMAIN} are required"
            )
        for family in domain.families:
            if family.domain_hierarchy[0] != domain.domain:
                raise ValidationError(
                    f"{proposal.identity} family {family.cluster_key!r} domain_hierarchy "
                    f"{family.domain_hierarchy!r} must start with its enclosing domain "
                    f"{domain.domain!r}"
                )


# ---------------------------------------------------------------------------
# Audit gates
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuditFinding:
    gate: AuditGate
    severity: Severity
    location: str
    detail: str


def audit_text_gates(location: str, *texts: str) -> tuple[AuditFinding, ...]:
    """Keyword-based scan for vendor/provider bias inside free-text fields."""
    findings: list[AuditFinding] = []
    blob = " \n ".join(t for t in texts if t).lower()
    for term in VENDOR_TERMS:
        if term in blob:
            findings.append(AuditFinding(
                AuditGate.VENDOR_PRODUCT_NAME, Severity.HIGH, location,
                f"mentions vendor/product term {term!r}",
            ))
    for marker in PROVIDER_SYNTAX_MARKERS:
        if marker in blob:
            findings.append(AuditFinding(
                AuditGate.PROVIDER_SPECIFIC_SYNTAX, Severity.HIGH, location,
                f"contains provider-specific request syntax {marker!r}",
            ))
    for phrase in VENDOR_FAVORING_PHRASES:
        if phrase in blob:
            findings.append(AuditFinding(
                AuditGate.VENDOR_FAVORING_STYLE, Severity.MEDIUM, location,
                f"vendor-favoring phrasing: {phrase!r}",
            ))
    for phrase in COT_PERSONA_PHRASES:
        if phrase in blob:
            findings.append(AuditFinding(
                AuditGate.COT_OR_PERSONA_AS_QUALITY, Severity.MEDIUM, location,
                f"treats chain-of-thought/persona as a quality signal: {phrase!r}",
            ))
    for phrase in CONTEXT_ASSUMPTION_PHRASES:
        if phrase in blob:
            findings.append(AuditFinding(
                AuditGate.MODEL_SPECIFIC_CONTEXT_ASSUMPTION, Severity.MEDIUM, location,
                f"assumes a specific model's context window: {phrase!r}",
            ))
    for phrase in CLARIFICATION_AS_SUCCESS_PHRASES:
        if phrase in blob:
            findings.append(AuditFinding(
                AuditGate.CLARIFICATION_AS_SUCCESS, Severity.HIGH, location,
                f"defines asking a clarifying question as success: {phrase!r}",
            ))
    for phrase in CLARIFICATION_REQUIRED_OR_ENCOURAGED_PHRASES:
        if phrase in blob:
            findings.append(AuditFinding(
                AuditGate.CLARIFICATION_REQUIRED_OR_ENCOURAGED, Severity.HIGH, location,
                f"requires or encourages asking a clarifying question: {phrase!r}",
            ))
    return tuple(findings)


def _use_case_texts(use_case: UseCase) -> tuple[str, ...]:
    texts = [use_case.title, use_case.description, *use_case.exclusions, *use_case.provider_bias_risks]
    for variant in use_case.difficulty_variants:
        texts.append(variant.natural_language_prompt)
        texts.append(variant.considerations)
    return tuple(texts)


def audit_proposal(proposal: TaxonomyProposal) -> tuple[AuditFinding, ...]:
    """Run every text/coverage/observable audit gate over one proposal."""
    findings: list[AuditFinding] = []
    domain_leaf_counts: dict[str, int] = {}
    tag_presence: set[str] = set()

    for domain in proposal.domains:
        domain_leaf_counts[domain.domain] = domain.leaf_count()
        for family in domain.families:
            family_loc = f"{proposal.identity}/{domain.domain}/{family.cluster_key}"
            findings.extend(audit_text_gates(family_loc, family.title))
            for use_case in family.use_cases:
                loc = f"{family_loc}/{use_case.key}"
                findings.extend(audit_text_gates(loc, *_use_case_texts(use_case)))
                tag_presence.update(tag.lower() for tag in use_case.tags)
                if not use_case.objective_observables:
                    findings.append(AuditFinding(
                        AuditGate.MISSING_ARTIFACT_OBSERVABLES, Severity.MEDIUM, loc,
                        "use case declares no objective observables",
                    ))

    total_leaves = sum(domain_leaf_counts.values()) or 1
    for domain_name, count in domain_leaf_counts.items():
        share = count / total_leaves
        if share > DOMAIN_OVERCONCENTRATION_THRESHOLD:
            findings.append(AuditFinding(
                AuditGate.DOMAIN_OVERCONCENTRATION, Severity.LOW,
                f"{proposal.identity}/{domain_name}",
                f"domain holds {count}/{total_leaves} ({share:.0%}) of this proposal's leaves",
            ))

    for tag, gate in REQUIRED_COVERAGE_TAGS.items():
        if tag not in tag_presence:
            findings.append(AuditFinding(
                gate, Severity.MEDIUM, str(proposal.identity),
                f"no use case tagged {tag!r} anywhere in the proposal",
            ))

    return tuple(findings)


def audit_author_overconcentration(taxonomy: "MergedTaxonomy") -> tuple[AuditFinding, ...]:
    accepted = taxonomy.accepted_families()
    if not accepted:
        return ()
    counts = {identity: 0 for identity in ALL_IDENTITIES}
    for family in accepted:
        for identity in family.contributing_identities:
            counts[identity] += 1
    total = sum(counts.values()) or 1
    findings = []
    for identity, count in counts.items():
        share = count / total
        if share > AUTHOR_OVERCONCENTRATION_THRESHOLD:
            findings.append(AuditFinding(
                AuditGate.AUTHOR_OVERCONCENTRATION, Severity.MEDIUM, str(identity),
                f"{identity} contributes to {count}/{total} ({share:.0%}) of accepted families",
            ))
    return tuple(findings)


# ---------------------------------------------------------------------------
# Cross-review
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReviewNote:
    target_domain: str
    target_cluster_key: str
    action: ReviewAction
    rationale: str
    severity: Severity | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.action, ReviewAction):
            raise ValidationError(f"unknown review action {self.action!r}")
        if self.action is ReviewAction.FLAG_VENDOR_BIAS and self.severity is None:
            raise ValidationError("FLAG_VENDOR_BIAS review notes must declare a severity")


@dataclass(frozen=True)
class DesignReview:
    reviewer: Identity
    proposal_identity: Identity
    brief_hash: str
    notes: tuple[ReviewNote, ...]

    def __post_init__(self) -> None:
        if self.reviewer == self.proposal_identity:
            raise ValidationError("a proposal cannot review itself")

    @property
    def content_hash(self) -> str:
        return content_hash_of(self)


def expected_review_pairs() -> tuple[tuple[Identity, Identity], ...]:
    """(reviewer, proposal_identity) pairs -- each proposal reviewed by both others."""
    return tuple(
        (reviewer, proposal_identity)
        for proposal_identity in ALL_IDENTITIES
        for reviewer in ALL_IDENTITIES
        if reviewer != proposal_identity
    )


def validate_cross_reviews(reviews: Sequence[DesignReview], brief_hash: str) -> None:
    """Enforce exactly six reviews: every proposal reviewed by both other identities."""
    expected = set(expected_review_pairs())
    seen: set[tuple[Identity, Identity]] = set()
    for review in reviews:
        if review.brief_hash != brief_hash:
            raise ValidationError(
                f"review by {review.reviewer} of {review.proposal_identity} is bound to a "
                "different brief hash than the one being validated"
            )
        pair = (review.reviewer, review.proposal_identity)
        if pair in seen:
            raise ValidationError(
                f"duplicate review: {review.reviewer} reviewing {review.proposal_identity}"
            )
        seen.add(pair)
    if len(reviews) != 6:
        raise ValidationError(f"expected exactly six cross-reviews, got {len(reviews)}")
    if seen != expected:
        missing = expected - seen
        extra = seen - expected
        raise ValidationError(
            f"cross-review set incomplete; missing={sorted(missing)} extra={sorted(extra)}"
        )


def unresolved_high_severity_vendor_bias(
    reviews: Sequence[DesignReview],
) -> tuple[ReviewNote, ...]:
    return tuple(
        note
        for review in reviews
        for note in review.notes
        if note.action == ReviewAction.FLAG_VENDOR_BIAS and note.severity == Severity.HIGH
    )


# ---------------------------------------------------------------------------
# Persistence (immutable author artifacts)
# ---------------------------------------------------------------------------


def save_json(path: Path, value: object) -> None:
    """Write ``value`` as canonical JSON, refusing to silently overwrite it.

    Re-saving byte-identical content is a no-op (idempotent). Attempting to
    save different content at a path that already holds an artifact raises
    :class:`FreezeError` -- proposals and reviews are immutable once authored.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    data = canonical_json(value)
    if path.exists():
        existing = path.read_bytes()
        if existing != data:
            raise FreezeError(f"refusing to overwrite immutable artifact at {path}")
        return
    path.write_bytes(data)


def proposal_path(directory: Path, identity: Identity) -> Path:
    return directory / f"{identity.value}.proposal.json"


def review_path(directory: Path, reviewer: Identity, proposal_identity: Identity) -> Path:
    return directory / f"{reviewer.value}__reviews__{proposal_identity.value}.json"


def save_proposal(proposal: TaxonomyProposal, directory: Path) -> Path:
    path = proposal_path(directory, proposal.identity)
    save_json(path, proposal)
    return path


def save_review(review: DesignReview, directory: Path) -> Path:
    path = review_path(directory, review.reviewer, review.proposal_identity)
    save_json(path, review)
    return path


# ---------------------------------------------------------------------------
# Mechanical merge and provenance
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WordingVariant:
    identity: Identity
    title: str


@dataclass(frozen=True)
class DissentEntry:
    identity: Identity
    wording: str
    severity: Severity


@dataclass(frozen=True)
class ReviewRecord:
    reviewer: Identity
    proposal_identity: Identity
    note: ReviewNote


@dataclass(frozen=True)
class MergedUseCase:
    key: str
    canonical_title: str
    canonical_description: str
    contributing_identities: tuple[Identity, ...]
    roles: tuple[ProfessionalRole, ...]
    modes: tuple[WorkMode, ...]
    capabilities: tuple[AbstractCapability, ...]
    artifact_classes: tuple[ArtifactClass, ...]
    objective_observables: tuple[str, ...]
    difficulty_variants: tuple[DifficultyVariant, ...]
    exclusions: tuple[str, ...]
    provider_bias_risks: tuple[str, ...]
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class HumanResolution:
    domain: str
    cluster_key: str
    resolved_by: str
    resolution: str
    resolved_at: str


@dataclass(frozen=True)
class MergedFamily:
    item_id: str
    domain: str
    cluster_key: str
    domain_hierarchy: tuple[str, ...]
    canonical_title: str
    contributing_identities: tuple[Identity, ...]
    wording_variants: tuple[WordingVariant, ...]
    use_cases: tuple[MergedUseCase, ...]
    accepted: bool
    acceptance_basis: str  # MULTI_PROPOSER | REVIEWER_CONSENSUS | UNRESOLVED
    merge_rationale: str
    review_records: tuple[ReviewRecord, ...]
    brief_hash: str
    version: str
    dissent: tuple[DissentEntry, ...] = ()
    human_resolutions: tuple[HumanResolution, ...] = ()
    frozen_at: str | None = None

    @property
    def content_hash(self) -> str:
        return content_hash_of(self)


@dataclass(frozen=True)
class MergedTaxonomy:
    brief_hash: str
    version: str
    families: tuple[MergedFamily, ...]
    minority_reports: tuple[MergedFamily, ...]

    @property
    def content_hash(self) -> str:
        return content_hash_of(self)

    def accepted_families(self) -> tuple[MergedFamily, ...]:
        return tuple(family for family in self.families if family.accepted)


def _dissent_severity(titles: Sequence[str]) -> Severity:
    """Word-overlap heuristic: near-identical wording is LOW, unrelated is HIGH."""
    token_sets = [set(re.findall(r"[a-z0-9]+", t.lower())) for t in titles]
    pairs = [(a, b) for i, a in enumerate(token_sets) for b in token_sets[i + 1:]]
    if not pairs:
        return Severity.LOW
    similarities = []
    for a, b in pairs:
        union = a | b
        similarities.append(len(a & b) / len(union) if union else 1.0)
    min_similarity = min(similarities)
    if min_similarity >= DISSENT_LOW_SIMILARITY_THRESHOLD:
        return Severity.LOW
    if min_similarity >= DISSENT_MEDIUM_SIMILARITY_THRESHOLD:
        return Severity.MEDIUM
    return Severity.HIGH


def _dedupe_use_cases(
    by_identity: Mapping[Identity, UseCaseFamily],
) -> tuple[MergedUseCase, ...]:
    groups: dict[str, dict[Identity, UseCase]] = {}
    for identity in sorted(by_identity, key=lambda i: i.value):
        for use_case in by_identity[identity].use_cases:
            norm_key = normalize_cluster_key(use_case.key or use_case.title)
            groups.setdefault(norm_key, {})[identity] = use_case

    merged: list[MergedUseCase] = []
    for norm_key in sorted(groups):
        contributors = groups[norm_key]
        ordered_identities = tuple(sorted(contributors, key=lambda i: i.value))
        canonical = contributors[ordered_identities[0]]
        all_tags = sorted({tag for uc in contributors.values() for tag in uc.tags})
        all_roles = sorted({r for uc in contributors.values() for r in uc.roles}, key=lambda x: x.value)
        all_modes = sorted({m for uc in contributors.values() for m in uc.modes}, key=lambda x: x.value)
        all_capabilities = sorted(
            {c for uc in contributors.values() for c in uc.capabilities}, key=lambda x: x.value
        )
        all_artifact_classes = sorted(
            {a for uc in contributors.values() for a in uc.artifact_classes}, key=lambda x: x.value
        )
        merged.append(MergedUseCase(
            key=norm_key,
            canonical_title=canonical.title,
            canonical_description=canonical.description,
            contributing_identities=ordered_identities,
            roles=tuple(all_roles),
            modes=tuple(all_modes),
            capabilities=tuple(all_capabilities),
            artifact_classes=tuple(all_artifact_classes),
            objective_observables=canonical.objective_observables,
            difficulty_variants=canonical.difficulty_variants,
            exclusions=canonical.exclusions,
            provider_bias_risks=canonical.provider_bias_risks,
            tags=tuple(all_tags),
        ))
    return tuple(merged)


def mechanical_merge(
    proposals: Mapping[Identity, TaxonomyProposal],
    reviews: Sequence[DesignReview],
    version: str = "1.0.0-draft",
) -> MergedTaxonomy:
    """Deterministically merge three proposals by normalized cluster key.

    A family is accepted when at least two proposers contributed an
    equivalent family (same normalized cluster key), or -- for a sole-origin
    family -- when both of the *other* two identities recorded an ACCEPT
    review note against that exact domain/cluster key. Everything else is
    retained, unaccepted, as a minority report. Every resulting item carries
    a stable ``item_id``, its own ``content_hash``, the full set of
    contributing identities, every review note that targeted it (with
    reviewer identity), a human-readable ``merge_rationale``, wording/dissent
    provenance, and the source ``brief_hash``/``version`` it was merged
    under.
    """
    if set(proposals) != set(ALL_IDENTITIES):
        raise ValidationError(
            f"mechanical_merge requires all three identities; got {sorted(proposals)}"
        )
    brief_hashes = {proposal.brief_hash for proposal in proposals.values()}
    if len(brief_hashes) != 1:
        raise ValidationError("proposals are not all bound to the identical brief hash")
    brief_hash = next(iter(brief_hashes))
    validate_cross_reviews(reviews, brief_hash)

    all_families: list[MergedFamily] = []

    for domain in MANDATORY_DOMAINS:
        clusters: dict[str, dict[Identity, UseCaseFamily]] = {}
        for identity, proposal in proposals.items():
            domain_proposal = next(
                (d for d in proposal.domains if d.domain == domain), None
            )
            if domain_proposal is None:
                continue
            for family in domain_proposal.families:
                norm_key = normalize_cluster_key(family.cluster_key or family.title)
                clusters.setdefault(norm_key, {})[identity] = family

        for cluster_key in sorted(clusters):
            by_identity = clusters[cluster_key]
            contributors = tuple(sorted(by_identity, key=lambda i: i.value))

            accepted = False
            basis = "UNRESOLVED"
            required_reviewers: set[Identity] = set()
            accepting_reviewers: set[Identity] = set()
            if len(contributors) >= 2:
                accepted = True
                basis = "MULTI_PROPOSER"
            else:
                sole_identity = contributors[0]
                required_reviewers = set(ALL_IDENTITIES) - {sole_identity}
                accepting_reviewers = {
                    review.reviewer
                    for review in reviews
                    if review.proposal_identity == sole_identity
                    and any(
                        note.target_domain == domain
                        and note.target_cluster_key == cluster_key
                        and note.action == ReviewAction.ACCEPT
                        for note in review.notes
                    )
                }
                if required_reviewers <= accepting_reviewers:
                    accepted = True
                    basis = "REVIEWER_CONSENSUS"

            titles = [by_identity[i].title for i in contributors]
            distinct_titles = {t.strip() for t in titles}
            wording_variants = tuple(
                WordingVariant(identity=i, title=by_identity[i].title) for i in contributors
            )
            if len(distinct_titles) <= 1:
                dissent: tuple[DissentEntry, ...] = ()
            else:
                dissent_severity = _dissent_severity(titles)
                dissent = tuple(
                    DissentEntry(identity=i, wording=by_identity[i].title, severity=dissent_severity)
                    for i in contributors
                )

            contributor_names = ", ".join(i.value for i in contributors)
            if basis == "MULTI_PROPOSER":
                merge_rationale = (
                    f"{len(contributors)} of {len(ALL_IDENTITIES)} identities ({contributor_names}) "
                    f"independently proposed an equivalent family under normalized cluster key "
                    f"{cluster_key!r}."
                )
            elif basis == "REVIEWER_CONSENSUS":
                merge_rationale = (
                    f"Sole-origin family from {contributors[0]} accepted: both other identities "
                    f"({', '.join(sorted(i.value for i in required_reviewers))}) recorded ACCEPT "
                    f"review notes against {domain}/{cluster_key}."
                )
            else:
                merge_rationale = (
                    f"Sole-origin family from {contributors[0]} retained as a minority report: "
                    f"reviewer consensus was not reached for {domain}/{cluster_key} "
                    f"({len(accepting_reviewers)}/{len(required_reviewers)} required reviewers accepted)."
                )

            review_records = tuple(
                ReviewRecord(reviewer=review.reviewer, proposal_identity=review.proposal_identity, note=note)
                for review in reviews
                for note in review.notes
                if note.target_domain == domain
                and normalize_cluster_key(note.target_cluster_key) == cluster_key
            )

            canonical_title = by_identity[contributors[0]].title
            domain_hierarchy = by_identity[contributors[0]].domain_hierarchy
            item_id = sha256_of(f"{domain}\x1f{cluster_key}".encode("utf-8"))

            merged_family = MergedFamily(
                item_id=item_id,
                domain=domain,
                cluster_key=cluster_key,
                domain_hierarchy=domain_hierarchy,
                canonical_title=canonical_title,
                contributing_identities=contributors,
                wording_variants=wording_variants,
                use_cases=_dedupe_use_cases(by_identity),
                accepted=accepted,
                acceptance_basis=basis,
                merge_rationale=merge_rationale,
                review_records=review_records,
                brief_hash=brief_hash,
                version=version,
                dissent=dissent,
            )
            all_families.append(merged_family)

    minority_reports = tuple(family for family in all_families if not family.accepted)
    return MergedTaxonomy(
        brief_hash=brief_hash,
        version=version,
        families=tuple(all_families),
        minority_reports=minority_reports,
    )


@dataclass(frozen=True)
class BiasWarning:
    ratio: float
    threshold: float
    triggered: bool
    accepted_count: int
    sole_origin_count: int


def sole_origin_bias_warning(taxonomy: MergedTaxonomy) -> BiasWarning:
    accepted = taxonomy.accepted_families()
    sole = tuple(f for f in accepted if len(f.contributing_identities) == 1)
    ratio = (len(sole) / len(accepted)) if accepted else 0.0
    return BiasWarning(
        ratio=ratio,
        threshold=SOLE_ORIGIN_WARNING_THRESHOLD,
        triggered=ratio > SOLE_ORIGIN_WARNING_THRESHOLD,
        accepted_count=len(accepted),
        sole_origin_count=len(sole),
    )


# ---------------------------------------------------------------------------
# Freeze
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FrozenTaxonomy:
    taxonomy: MergedTaxonomy
    content_hash: str
    brief_hash: str
    schema_hash: str
    approved_by: str
    frozen_at: str
    bias_warning: BiasWarning
    human_resolutions: tuple[HumanResolution, ...] = ()

    @property
    def version(self) -> str:
        # Derived from the frozen taxonomy itself -- there is exactly one
        # authoritative version value, not a second copy stored here.
        return self.taxonomy.version


def freeze_taxonomy(
    taxonomy: MergedTaxonomy,
    reviews: Sequence[DesignReview],
    brief: NeutralBriefRecord,
    *,
    user_approved_by: str | None,
    human_resolutions: Sequence[HumanResolution] = (),
    frozen_at: datetime | None = None,
) -> FrozenTaxonomy:
    """Freeze a merged taxonomy. User approval is a mandatory prerequisite.

    Freezing also fails while any high-severity FLAG_VENDOR_BIAS review note
    remains unresolved (i.e. has no matching :class:`HumanResolution`).
    Applicable human resolutions are persisted onto the matching item(s) in
    the returned, frozen copy of the taxonomy -- they are not merely accepted
    as an unrecorded argument to this call.
    """
    if brief.approval_status is not ApprovalStatus.APPROVED:
        raise FreezeError("neutral brief has not been approved by the user")
    if not user_approved_by or not user_approved_by.strip():
        raise FreezeError("freezing the taxonomy requires explicit user approval")
    if taxonomy.brief_hash != brief.content_hash:
        raise FreezeError("merged taxonomy is not bound to the approved neutral brief")

    resolutions_by_key: dict[tuple[str, str], list[HumanResolution]] = {}
    for resolution in human_resolutions:
        resolutions_by_key.setdefault((resolution.domain, resolution.cluster_key), []).append(resolution)

    resolved_keys = set(resolutions_by_key)
    blocking = [
        note
        for note in unresolved_high_severity_vendor_bias(reviews)
        if (note.target_domain, note.target_cluster_key) not in resolved_keys
    ]
    if blocking:
        locations = "; ".join(f"{n.target_domain}/{n.target_cluster_key}" for n in blocking)
        raise FreezeError(
            f"{len(blocking)} unresolved high-severity vendor-bias flag(s) block freeze: {locations}"
        )

    timestamp = frozen_at or datetime.now(timezone.utc)
    frozen_at_iso = timestamp.isoformat()

    def stamp(family: MergedFamily) -> MergedFamily:
        applicable = tuple(resolutions_by_key.get((family.domain, family.cluster_key), ()))
        return replace(family, human_resolutions=applicable, frozen_at=frozen_at_iso)

    frozen_families = tuple(stamp(family) for family in taxonomy.families)
    families_by_id = {family.item_id: family for family in frozen_families}
    frozen_minority = tuple(
        families_by_id[family.item_id] for family in taxonomy.minority_reports
    )
    frozen_snapshot = replace(taxonomy, families=frozen_families, minority_reports=frozen_minority)

    return FrozenTaxonomy(
        taxonomy=frozen_snapshot,
        content_hash=frozen_snapshot.content_hash,
        brief_hash=brief.content_hash,
        schema_hash=brief.schema_hash,
        approved_by=user_approved_by,
        frozen_at=frozen_at_iso,
        bias_warning=sole_origin_bias_warning(frozen_snapshot),
        human_resolutions=tuple(human_resolutions),
    )


# ---------------------------------------------------------------------------
# Gap reports
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GapBrief:
    text: str
    reason: str
    content_hash: str


def make_gap_brief(text: str, reason: str) -> GapBrief:
    return GapBrief(text=text, reason=reason, content_hash=sha256_of(text.encode("utf-8")))


@dataclass(frozen=True)
class GapProposal:
    identity: Identity
    gap_brief_hash: str
    domain: str
    families: tuple[UseCaseFamily, ...]


def validate_gap_proposals(
    gap_brief: GapBrief, proposals: Mapping[Identity, GapProposal]
) -> None:
    """A gap report requires all three identities bound to the identical gap brief."""
    if set(proposals) != set(ALL_IDENTITIES):
        missing = set(ALL_IDENTITIES) - set(proposals)
        raise ValidationError(f"gap report requires all three identities; missing={sorted(missing)}")
    for identity, gap_proposal in proposals.items():
        if gap_proposal.identity != identity:
            raise ValidationError(
                f"gap proposal keyed under {identity} declares identity {gap_proposal.identity}"
            )
        if gap_proposal.gap_brief_hash != gap_brief.content_hash:
            raise ValidationError(
                f"{identity} gap proposal is not bound to the identical gap brief hash"
            )


__all__ = [
    "REPO_ROOT", "DEFAULT_BRIEF_PATH", "TAXONOMY_SCHEMA_PATH", "REVIEW_SCHEMA_PATH",
    "MANDATORY_DOMAINS", "MIN_LEAF_USE_CASES_PER_DOMAIN", "SOLE_ORIGIN_WARNING_THRESHOLD",
    "Identity", "ALL_IDENTITIES", "ApprovalStatus", "Severity", "AuditGate",
    "VENDOR_TERMS", "PROVIDER_SYNTAX_MARKERS",
    "canonical_json", "sha256_of", "content_hash_of", "normalize_cluster_key",
    "NeutralBriefRecord", "load_neutral_brief", "validate_brief_structure",
    "approve_neutral_brief",
    "ProfessionalRole", "WorkMode", "AbstractCapability", "ArtifactClass", "DifficultyBand",
    "REQUIRED_DIFFICULTY_BANDS", "DifficultyVariant",
    "UseCase", "UseCaseFamily", "DomainProposal", "TaxonomyProposal", "validate_proposal",
    "AuditFinding", "audit_text_gates", "audit_proposal", "audit_author_overconcentration",
    "ReviewNote", "DesignReview", "expected_review_pairs", "validate_cross_reviews",
    "unresolved_high_severity_vendor_bias",
    "save_json", "proposal_path", "review_path", "save_proposal", "save_review",
    "WordingVariant", "DissentEntry", "ReviewRecord", "MergedUseCase", "MergedFamily",
    "HumanResolution", "MergedTaxonomy",
    "mechanical_merge", "BiasWarning", "sole_origin_bias_warning",
    "FrozenTaxonomy", "freeze_taxonomy",
    "GapBrief", "make_gap_brief", "GapProposal", "validate_gap_proposals",
]
