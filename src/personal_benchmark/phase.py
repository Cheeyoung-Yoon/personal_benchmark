"""Phase guards for DESIGN / SMOKE and forbidden scored operations.

Only DESIGN and SMOKE are permitted in this release. Rubric finalization,
candidate runs, judge runs, scores, pilot, audit scoring, and leaderboard
commands raise PhaseError. Design and smoke records are non-scorable.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, MutableMapping, Sequence

from personal_benchmark.core import Phase, RunKind, primitive
from personal_benchmark.errors import PhaseError, SmokeBudgetError, ValidationError

# Phases that may be entered in this release.
PERMITTED_PHASES: frozenset[Phase] = frozenset({Phase.DESIGN, Phase.SMOKE})

# Explicit names of operations that remain phase-gated.
FORBIDDEN_OPERATIONS: frozenset[str] = frozenset(
    {
        "rubric_finalization",
        "finalize_rubric",
        "candidate_run",
        "run_candidate",
        "judge_run",
        "run_judge",
        "score",
        "scores",
        "compute_scores",
        "pilot",
        "run_pilot",
        "audit_scoring",
        "leaderboard",
        "publish_leaderboard",
        "insert_score",
        "scoring_insert",
    }
)

# Seven unique initial smoke profiles (one call each per campaign).
INITIAL_SMOKE_PROFILES: tuple[str, ...] = (
    "sol",
    "terra",
    "luna",
    "opus",
    "sonnet",
    "haiku",
    "grok-4.5",
)

SMOKE_BUDGET_PER_CAMPAIGN: int = len(INITIAL_SMOKE_PROFILES)


@dataclass(frozen=True)
class PhaseRecord:
    """Non-scorable design or smoke activity record."""

    record_id: str
    kind: RunKind
    phase: Phase
    profile: str | None
    campaign_id: str | None
    payload: Mapping[str, Any]
    created_at: float
    scorable: bool = False

    def to_primitive(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "kind": self.kind.value if hasattr(self.kind, "value") else str(self.kind),
            "phase": self.phase.value if hasattr(self.phase, "value") else str(self.phase),
            "profile": self.profile,
            "campaign_id": self.campaign_id,
            "payload": dict(self.payload),
            "created_at": self.created_at,
            "scorable": self.scorable,
        }


@dataclass
class SmokeCampaign:
    """Tracks one-call-per-profile budget for a named smoke campaign."""

    campaign_id: str
    profiles: tuple[str, ...] = INITIAL_SMOKE_PROFILES
    _used: MutableMapping[str, str] = field(default_factory=dict)  # profile -> record_id

    def remaining(self) -> tuple[str, ...]:
        return tuple(p for p in self.profiles if p not in self._used)

    def used_profiles(self) -> tuple[str, ...]:
        return tuple(sorted(self._used))

    def is_exhausted(self) -> bool:
        return len(self._used) >= len(self.profiles)

    def consume(self, profile: str, record_id: str) -> None:
        if profile not in self.profiles:
            raise SmokeBudgetError(
                f"profile {profile!r} is not part of smoke campaign {self.campaign_id}; "
                f"allowed: {list(self.profiles)}"
            )
        if profile in self._used:
            raise SmokeBudgetError(
                f"duplicate smoke call for profile {profile!r} in campaign "
                f"{self.campaign_id}; already used by record {self._used[profile]}"
            )
        if len(self._used) >= len(self.profiles):
            raise SmokeBudgetError(
                f"smoke campaign {self.campaign_id} budget exhausted "
                f"({len(self.profiles)} calls); create a new campaign explicitly"
            )
        self._used[profile] = record_id

    def to_primitive(self) -> dict[str, Any]:
        return {
            "campaign_id": self.campaign_id,
            "profiles": list(self.profiles),
            "used": dict(self._used),
            "remaining": list(self.remaining()),
        }


@dataclass
class ScoringLedger:
    """Scoring store that rejects design/smoke records."""

    _entries: list[dict[str, Any]] = field(default_factory=list)

    def insert(self, record: PhaseRecord | Mapping[str, Any]) -> None:
        if isinstance(record, PhaseRecord):
            if not record.scorable:
                raise PhaseError(
                    "design and smoke records are non-scorable and cannot be "
                    "inserted into scoring"
                )
            if record.kind in (RunKind.DESIGN, RunKind.SMOKE):
                raise PhaseError(
                    f"{record.kind.value} records cannot be inserted into scoring"
                )
            if record.phase in (Phase.DESIGN, Phase.SMOKE):
                raise PhaseError(
                    f"records from phase {record.phase.value} cannot enter scoring"
                )
            payload = record.to_primitive()
        else:
            scorable = record.get("scorable", False)
            kind = str(record.get("kind", "")).lower()
            phase = str(record.get("phase", "")).upper()
            if not scorable or kind in {"design", "smoke"} or phase in {"DESIGN", "SMOKE"}:
                raise PhaseError(
                    "non-scorable design/smoke records cannot be inserted into scoring"
                )
            payload = dict(record)
        self._entries.append(payload)

    def __len__(self) -> int:
        return len(self._entries)

    def entries(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(e) for e in self._entries)


class PhaseController:
    """Authoritative phase state machine for the personal benchmark harness."""

    def __init__(
        self,
        *,
        initial: Phase = Phase.DESIGN,
        state_path: Path | None = None,
    ) -> None:
        if initial not in PERMITTED_PHASES:
            raise PhaseError(
                f"cannot start in forbidden phase {initial}; "
                f"permitted: {sorted(p.value for p in PERMITTED_PHASES)}"
            )
        self._phase = initial
        self._state_path = Path(state_path) if state_path else None
        self._records: list[PhaseRecord] = []
        self._campaigns: dict[str, SmokeCampaign] = {}
        self._active_campaign_id: str | None = None
        self._scoring = ScoringLedger()
        self._persist()

    # -- phase state ---------------------------------------------------------

    @property
    def phase(self) -> Phase:
        return self._phase

    @property
    def scoring(self) -> ScoringLedger:
        return self._scoring

    def permitted_phases(self) -> frozenset[Phase]:
        return PERMITTED_PHASES

    def assert_permitted(self, phase: Phase | None = None) -> None:
        target = phase if phase is not None else self._phase
        if target not in PERMITTED_PHASES:
            raise PhaseError(
                f"phase {target.value} is not permitted in this release; "
                f"allowed: {sorted(p.value for p in PERMITTED_PHASES)}"
            )

    def transition_to(self, target: Phase) -> None:
        if target not in PERMITTED_PHASES:
            raise PhaseError(
                f"cannot transition to {target.value}; "
                f"only DESIGN and SMOKE are permitted in this release"
            )
        # DESIGN <-> SMOKE are allowed freely within the permitted set.
        self._phase = target
        self._persist()

    # -- forbidden operations ------------------------------------------------

    def require_operation(self, operation: str) -> None:
        """Raise PhaseError for any scored/benchmark operation."""
        key = operation.strip().lower().replace("-", "_").replace(" ", "_")
        if key in FORBIDDEN_OPERATIONS or any(
            key == op or key.endswith(f"_{op}") or key.startswith(f"{op}_")
            for op in FORBIDDEN_OPERATIONS
        ):
            raise PhaseError(
                f"operation {operation!r} is forbidden while project is in "
                f"{self._phase.value}; scored benchmark activity is not enabled"
            )
        # Also block if current phase is not design/smoke (defensive).
        self.assert_permitted()

    def finalize_rubric(self, *args: Any, **kwargs: Any) -> None:
        self.require_operation("rubric_finalization")

    def run_candidate(self, *args: Any, **kwargs: Any) -> None:
        self.require_operation("candidate_run")

    def run_judge(self, *args: Any, **kwargs: Any) -> None:
        self.require_operation("judge_run")

    def compute_scores(self, *args: Any, **kwargs: Any) -> None:
        self.require_operation("scores")

    def run_pilot(self, *args: Any, **kwargs: Any) -> None:
        self.require_operation("pilot")

    def audit_scoring(self, *args: Any, **kwargs: Any) -> None:
        self.require_operation("audit_scoring")

    def leaderboard(self, *args: Any, **kwargs: Any) -> None:
        self.require_operation("leaderboard")

    def insert_into_scoring(self, record: PhaseRecord | Mapping[str, Any]) -> None:
        """Always routes through the scoring ledger (rejects non-scorable)."""
        self._scoring.insert(record)

    # -- design records ------------------------------------------------------

    def record_design(
        self,
        payload: Mapping[str, Any] | None = None,
        *,
        record_id: str | None = None,
    ) -> PhaseRecord:
        self.assert_permitted()
        if self._phase not in (Phase.DESIGN, Phase.SMOKE):
            raise PhaseError("design records only allowed in DESIGN or SMOKE")
        rec = PhaseRecord(
            record_id=record_id or f"design-{uuid.uuid4().hex[:12]}",
            kind=RunKind.DESIGN,
            phase=Phase.DESIGN,
            profile=None,
            campaign_id=None,
            payload=dict(payload or {}),
            created_at=time.time(),
            scorable=False,
        )
        self._records.append(rec)
        self._persist()
        return rec

    # -- smoke campaign + budget ---------------------------------------------

    def create_smoke_campaign(
        self,
        campaign_id: str | None = None,
        *,
        profiles: Sequence[str] | None = None,
        activate: bool = True,
    ) -> SmokeCampaign:
        """Explicitly create a distinctly identified smoke campaign."""
        self.assert_permitted()
        cid = campaign_id or f"smoke-{uuid.uuid4().hex[:12]}"
        if cid in self._campaigns:
            raise ValidationError(f"smoke campaign already exists: {cid}")
        profs = tuple(profiles) if profiles is not None else INITIAL_SMOKE_PROFILES
        if len(profs) != len(set(profs)):
            raise ValidationError("smoke campaign profiles must be unique")
        campaign = SmokeCampaign(campaign_id=cid, profiles=profs)
        self._campaigns[cid] = campaign
        if activate:
            self._active_campaign_id = cid
            if self._phase != Phase.SMOKE:
                self._phase = Phase.SMOKE
        self._persist()
        return campaign

    def get_campaign(self, campaign_id: str | None = None) -> SmokeCampaign:
        cid = campaign_id or self._active_campaign_id
        if cid is None:
            raise SmokeBudgetError(
                "no active smoke campaign; create one with create_smoke_campaign()"
            )
        if cid not in self._campaigns:
            raise SmokeBudgetError(f"unknown smoke campaign: {cid}")
        return self._campaigns[cid]

    @property
    def active_campaign_id(self) -> str | None:
        return self._active_campaign_id

    def record_smoke(
        self,
        profile: str,
        payload: Mapping[str, Any] | None = None,
        *,
        campaign_id: str | None = None,
        record_id: str | None = None,
    ) -> PhaseRecord:
        """Record one non-scored smoke call for a profile.

        Enforces the seven-profile, one-call-each budget. A duplicate or
        eighth call on the same campaign raises SmokeBudgetError. A new
        distinctly identified campaign must be created explicitly to continue.
        """
        self.assert_permitted()
        if self._phase not in (Phase.DESIGN, Phase.SMOKE):
            raise PhaseError("smoke calls require DESIGN or SMOKE phase")
        # Auto-transition into SMOKE when first smoke is recorded.
        if self._phase != Phase.SMOKE:
            self._phase = Phase.SMOKE

        cid = campaign_id or self._active_campaign_id
        if cid is None:
            # Create the default initial campaign lazily once.
            campaign = self.create_smoke_campaign(
                campaign_id="smoke-initial",
                profiles=INITIAL_SMOKE_PROFILES,
                activate=True,
            )
        else:
            campaign = self.get_campaign(cid)

        rid = record_id or f"smoke-{profile}-{uuid.uuid4().hex[:8]}"
        campaign.consume(profile, rid)

        rec = PhaseRecord(
            record_id=rid,
            kind=RunKind.SMOKE,
            phase=Phase.SMOKE,
            profile=profile,
            campaign_id=campaign.campaign_id,
            payload=dict(payload or {}),
            created_at=time.time(),
            scorable=False,
        )
        self._records.append(rec)
        self._persist()
        return rec

    def smoke_budget_status(
        self, campaign_id: str | None = None
    ) -> dict[str, Any]:
        campaign = self.get_campaign(campaign_id)
        return {
            "campaign_id": campaign.campaign_id,
            "budget": len(campaign.profiles),
            "used": list(campaign.used_profiles()),
            "remaining": list(campaign.remaining()),
            "profiles": list(campaign.profiles),
        }

    # -- introspection -------------------------------------------------------

    def records(
        self, *, kind: RunKind | None = None
    ) -> tuple[PhaseRecord, ...]:
        if kind is None:
            return tuple(self._records)
        return tuple(r for r in self._records if r.kind == kind)

    def all_scorable_records(self) -> tuple[PhaseRecord, ...]:
        """Design/smoke are never scorable; always empty in this release."""
        return tuple(r for r in self._records if r.scorable)

    # -- persistence ---------------------------------------------------------

    def _persist(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "phase": self._phase.value,
            "active_campaign_id": self._active_campaign_id,
            "campaigns": {
                cid: c.to_primitive() for cid, c in self._campaigns.items()
            },
            "records": [r.to_primitive() for r in self._records],
        }
        self._state_path.write_text(
            json.dumps(primitive(payload), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def ensure_phase_allows_scoring(phase: Phase) -> None:
    """Helper used by future scoring modules — always fails for now."""
    if phase in (Phase.DESIGN, Phase.SMOKE):
        raise PhaseError(
            f"scoring is not allowed in phase {phase.value}"
        )
    raise PhaseError(
        f"phase {phase.value} is not enabled in this release"
    )


__all__ = [
    "PERMITTED_PHASES",
    "FORBIDDEN_OPERATIONS",
    "INITIAL_SMOKE_PROFILES",
    "SMOKE_BUDGET_PER_CAMPAIGN",
    "PhaseRecord",
    "SmokeCampaign",
    "ScoringLedger",
    "PhaseController",
    "ensure_phase_allows_scoring",
]
