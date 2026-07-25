"""Canonical synthetic-data snapshots from either PostgreSQL or SQLite."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .canonical import atomic_write_json, content_hash
from .errors import ValidationError

EXPORT_TABLES = ("design_records", "smoke_campaigns", "smoke_records", "campaign_plans")


def _primitive(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _primitive(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_primitive(item) for item in value]
    return value


def export_snapshot(store: Any, output: Path) -> dict[str, Any]:
    """Write an auditable JSON snapshot; no external data is read or fetched."""
    output.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {"format": "canonical-json", "tables": {}}
    for table in EXPORT_TABLES:
        rows = _primitive(store.rows(table))
        atomic_write_json(output / f"{table}.json", rows)
        manifest["tables"][table] = {
            "rows": len(rows),
            "content_hash": content_hash(rows),
        }
    atomic_write_json(output / "manifest.json", manifest)
    verify_snapshot(store, output)
    return manifest


def verify_snapshot(store: Any, output: Path) -> None:
    for table in EXPORT_TABLES:
        path = output / f"{table}.json"
        if not path.exists():
            raise ValidationError(f"snapshot is missing {path.name}")
        snapshot_rows = json.loads(path.read_text(encoding="utf-8"))
        source_rows = _primitive(store.rows(table))
        if content_hash(snapshot_rows) != content_hash(source_rows):
            raise ValidationError(f"source/snapshot disagreement for {table}")

