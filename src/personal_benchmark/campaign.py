"""Pure campaign planning and cost estimation; no execution occurs here."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Mapping

from .canonical import content_hash
from .core import Phase
from .errors import ValidationError


@dataclass(frozen=True)
class CampaignPlan:
    campaign_id: str
    phase: Phase
    task_ids: tuple[str, ...]
    model_profile_ids: tuple[str, ...]
    variants: tuple[str, ...] = ("solid", "unsolid", "shaky")
    repetitions: int = 3

    def __post_init__(self) -> None:
        if not self.campaign_id.strip():
            raise ValidationError("campaign_id is required")
        if not self.task_ids or not self.model_profile_ids:
            raise ValidationError("campaign requires tasks and model profiles")
        if self.repetitions < 1:
            raise ValidationError("repetitions must be positive")
        if set(self.variants) - {"solid", "unsolid", "shaky"}:
            raise ValidationError("variants must be solid, unsolid, or shaky")

    @property
    def candidate_run_count(self) -> int:
        return len(self.task_ids) * len(self.model_profile_ids) * len(self.variants) * self.repetitions

    @property
    def plan_hash(self) -> str:
        return content_hash(asdict(self))

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["phase"] = self.phase.value
        result["candidate_run_count"] = self.candidate_run_count
        result["plan_hash"] = self.plan_hash
        return result


def estimate_campaign(
    plan: CampaignPlan,
    per_profile: Mapping[str, Mapping[str, float | int | str]],
) -> dict[str, Any]:
    """Estimate cost/time without enabling or running the campaign."""
    total_cost = Decimal("0")
    total_seconds = Decimal("0")
    per_model_runs = len(plan.task_ids) * len(plan.variants) * plan.repetitions
    missing: list[str] = []
    for profile_id in plan.model_profile_ids:
        rates = per_profile.get(profile_id)
        if rates is None:
            missing.append(profile_id)
            continue
        total_cost += Decimal(str(rates.get("estimated_cost_per_run", 0))) * per_model_runs
        total_seconds += Decimal(str(rates.get("estimated_seconds_per_run", 0))) * per_model_runs
    return {
        "campaign_id": plan.campaign_id,
        "candidate_run_count": plan.candidate_run_count,
        "estimated_cost": float(total_cost) if not missing else None,
        "estimated_seconds": float(total_seconds) if not missing else None,
        "missing_profiles": missing,
        "non_executing_estimate": True,
    }

