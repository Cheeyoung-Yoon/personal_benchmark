"""Small dependency-free contracts shared by independently owned modules."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Mapping, Sequence


class Phase(StrEnum):
    DESIGN = "DESIGN"
    SMOKE = "SMOKE"
    RUBRIC = "RUBRIC"
    PILOT = "PILOT"
    BENCHMARK = "BENCHMARK"


class RunKind(StrEnum):
    DESIGN = "design"
    SMOKE = "smoke"
    CANDIDATE = "candidate"
    JUDGE = "judge"


class ResultStatus(StrEnum):
    SUCCESS = "SUCCESS"
    TASK_FAIL_CAPABILITY = "TASK_FAIL_CAPABILITY"
    RUN_INVALID_PROVIDER_MUTATION = "RUN_INVALID_PROVIDER_MUTATION"
    INFRASTRUCTURE_FAILURE = "INFRASTRUCTURE_FAILURE"


class ReviewAction(StrEnum):
    ACCEPT = "ACCEPT"
    FLAG_VENDOR_BIAS = "FLAG_VENDOR_BIAS"
    FLAG_SCOPE = "FLAG_SCOPE"
    FLAG_DUPLICATE = "FLAG_DUPLICATE"
    FLAG_AMBIGUITY = "FLAG_AMBIGUITY"
    FLAG_UNGRADABLE = "FLAG_UNGRADABLE"
    PROPOSE_REPHRASE = "PROPOSE_REPHRASE"
    PROPOSE_SPLIT = "PROPOSE_SPLIT"
    PROPOSE_MERGE = "PROPOSE_MERGE"
    PROPOSE_DROP = "PROPOSE_DROP"
    PROPOSE_COVERAGE = "PROPOSE_COVERAGE"


@dataclass(frozen=True)
class CanonicalRequest:
    messages: tuple[Mapping[str, Any], ...]
    tools: tuple[Mapping[str, Any], ...] = ()
    task_parameters: Mapping[str, Any] = field(default_factory=dict)
    fixture_manifest: Mapping[str, Any] = field(default_factory=dict)
    artifact_contract: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CapabilityFailure:
    missing: tuple[str, ...]
    quality: float = 0.0
    speed_seconds: float | None = None
    usage: Mapping[str, int] | None = None
    status: ResultStatus = ResultStatus.TASK_FAIL_CAPABILITY


@dataclass(frozen=True)
class ProviderExecution:
    output: Mapping[str, Any]
    started: bool
    elapsed_seconds: float | None = None
    usage: Mapping[str, int] | None = None
    events: tuple[Mapping[str, Any], ...] = ()
    artifacts: tuple[Path, ...] = ()
    wire_request: CanonicalRequest | None = None
    requested_model: str | None = None
    resolved_model: str | None = None


def primitive(value: Any) -> Any:
    """Convert dataclass/enum/path containers to stable JSON primitives."""
    if is_dataclass(value):
        return primitive(asdict(value))
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): primitive(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        seq: Sequence[Any] = sorted(value) if isinstance(value, (set, frozenset)) else value
        return [primitive(v) for v in seq]
    return value

