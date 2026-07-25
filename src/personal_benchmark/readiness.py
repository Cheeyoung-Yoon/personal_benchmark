"""Evidence-based phase readiness reporting."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .canonical import content_hash, tree_hash
from .storage import BenchmarkStore


@dataclass(frozen=True)
class ReadinessCheck:
    check_id: str
    passed: bool
    detail: str
    blocking: bool = True


def build_readiness(project_root: Path, repository_root: Path | None = None) -> dict[str, Any]:
    repository_root = repository_root or Path.cwd()
    checks: list[ReadinessCheck] = []
    brief_path = repository_root / "docs" / "neutral-taxonomy-brief.md"
    approved_path = project_root / "taxonomy-brief-approval.json"
    checks.append(ReadinessCheck("neutral_brief_exists", brief_path.exists(), str(brief_path)))
    approved = False
    if approved_path.exists():
        try:
            approval = json.loads(approved_path.read_text(encoding="utf-8"))
            approved = bool(approval.get("approved"))
        except (OSError, json.JSONDecodeError):
            approved = False
    checks.append(ReadinessCheck("user_approved_brief", approved, "required before proposal generation"))

    taxonomy_dir = project_root / "registries" / "taxonomy"
    frozen = list(taxonomy_dir.glob("frozen-*.json")) if taxonomy_dir.exists() else []
    checks.append(ReadinessCheck("frozen_taxonomy", len(frozen) == 1, f"found {len(frozen)}"))

    design_counts: dict[str, int] = {}
    smoke_count = 0
    score_count = 0
    db_path = project_root / "state.sqlite"
    if db_path.exists():
        with BenchmarkStore(db_path) as store:
            design_rows = store.rows("design_records")
            for row in design_rows:
                design_counts[row["record_type"]] = design_counts.get(row["record_type"], 0) + 1
            counts = store.counts()
            smoke_count = counts["smoke_records"]
            score_count = counts["score_records"]
    checks.extend(
        [
            ReadinessCheck("three_proposals", design_counts.get("proposal", 0) == 3, str(design_counts)),
            ReadinessCheck("six_reviews", design_counts.get("review", 0) == 6, str(design_counts)),
            ReadinessCheck("seven_smokes", smoke_count == 7, f"found {smoke_count}"),
            ReadinessCheck("no_scores", score_count == 0, f"found {score_count}"),
            ReadinessCheck(
                "claude_readiness_review",
                (repository_root / "reports" / "claude-readiness-review.md").exists(),
                "independent combined-system review",
            ),
            ReadinessCheck(
                "grok_readiness_review",
                (repository_root / "reports" / "grok-readiness-review.md").exists(),
                "independent combined-system review",
            ),
        ]
    )
    return {
        "ready": all(check.passed or not check.blocking for check in checks),
        "checks": [asdict(check) for check in checks],
        "taxonomy_registry_hash": tree_hash(taxonomy_dir),
        "report_hash": content_hash([asdict(check) for check in checks]),
    }

