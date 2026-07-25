"""SQLite source of truth with strict design/smoke/scoring isolation."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator, Mapping

from .canonical import canonical_json_bytes, redact
from .core import Phase, ResultStatus, RunKind
from .errors import PhaseError, ValidationError


SCHEMA_VERSION = 1


class BenchmarkStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self._create_schema()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "BenchmarkStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connection:
            yield self.connection

    def _create_schema(self) -> None:
        with self.connection:
            self.connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS design_records (
                    record_id TEXT PRIMARY KEY,
                    record_type TEXT NOT NULL,
                    agent_id TEXT,
                    brief_hash TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    CHECK (json_valid(payload_json))
                );
                CREATE TABLE IF NOT EXISTS smoke_campaigns (
                    campaign_id TEXT PRIMARY KEY,
                    explicit_new_campaign INTEGER NOT NULL DEFAULT 0 CHECK(explicit_new_campaign IN (0,1)),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS smoke_records (
                    smoke_id TEXT PRIMARY KEY,
                    campaign_id TEXT NOT NULL REFERENCES smoke_campaigns(campaign_id),
                    profile_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    requested_model_id TEXT NOT NULL,
                    resolved_model_id TEXT,
                    provider_default_effort TEXT,
                    run_kind TEXT NOT NULL DEFAULT 'smoke' CHECK(run_kind = 'smoke'),
                    scorable INTEGER NOT NULL DEFAULT 0 CHECK(scorable = 0),
                    leaderboard_eligible INTEGER NOT NULL DEFAULT 0 CHECK(leaderboard_eligible = 0),
                    quality_score REAL CHECK(quality_score IS NULL),
                    status TEXT NOT NULL,
                    elapsed_seconds REAL,
                    usage_json TEXT,
                    artifact_json TEXT,
                    wire_hashes_json TEXT,
                    events_json TEXT,
                    blocker TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(campaign_id, profile_id)
                );
                CREATE TABLE IF NOT EXISTS score_records (
                    score_id TEXT PRIMARY KEY,
                    run_kind TEXT NOT NULL CHECK(run_kind IN ('candidate','judge')),
                    quality_score REAL NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS campaign_plans (
                    campaign_id TEXT PRIMARY KEY,
                    phase TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            self.connection.execute(
                "INSERT OR REPLACE INTO metadata(key,value) VALUES('schema_version',?)",
                (str(SCHEMA_VERSION),),
            )

    @staticmethod
    def _json(value: Any) -> str:
        return canonical_json_bytes(redact(value)).decode("utf-8")

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    def add_design_record(
        self,
        record_id: str,
        record_type: str,
        payload: Mapping[str, Any],
        *,
        agent_id: str | None = None,
        brief_hash: str | None = None,
    ) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO design_records VALUES(?,?,?,?,?,?)",
                (record_id, record_type, agent_id, brief_hash, self._json(payload), self._now()),
            )

    def create_smoke_campaign(self, campaign_id: str, *, explicit_new_campaign: bool = False) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO smoke_campaigns VALUES(?,?,?)",
                (campaign_id, int(explicit_new_campaign), self._now()),
            )

    def smoke_profiles(self, campaign_id: str) -> set[str]:
        rows = self.connection.execute(
            "SELECT profile_id FROM smoke_records WHERE campaign_id=?", (campaign_id,)
        )
        return {str(row[0]) for row in rows}

    def smoke_campaign_exists(self, campaign_id: str) -> bool:
        return self.connection.execute(
            "SELECT 1 FROM smoke_campaigns WHERE campaign_id=?", (campaign_id,)
        ).fetchone() is not None

    def add_smoke_record(self, record: Mapping[str, Any]) -> None:
        if record.get("run_kind", RunKind.SMOKE.value) != RunKind.SMOKE.value:
            raise ValidationError("smoke record run_kind must be smoke")
        if bool(record.get("scorable", False)) or record.get("quality_score") is not None:
            raise ValidationError("smoke records are never scorable and have no quality score")
        columns = (
            "smoke_id", "campaign_id", "profile_id", "provider_id",
            "requested_model_id", "resolved_model_id", "provider_default_effort",
            "run_kind", "scorable", "leaderboard_eligible", "quality_score", "status",
            "elapsed_seconds", "usage_json", "artifact_json", "wire_hashes_json",
            "events_json", "blocker", "created_at",
        )
        values = (
            record["smoke_id"], record["campaign_id"], record["profile_id"], record["provider_id"],
            record["requested_model_id"], record.get("resolved_model_id"),
            record.get("provider_default_effort"), RunKind.SMOKE.value, 0, 0, None,
            str(record["status"]), record.get("elapsed_seconds"),
            self._json(record["usage"]) if record.get("usage") is not None else None,
            self._json(record["artifact"]) if record.get("artifact") is not None else None,
            self._json(record["wire_hashes"]) if record.get("wire_hashes") is not None else None,
            self._json(record.get("events", [])), record.get("blocker"), self._now(),
        )
        with self.connection:
            self.connection.execute(
                f"INSERT INTO smoke_records({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                values,
            )

    def add_score_record(self, *_: object, phase: Phase = Phase.DESIGN, **__: object) -> None:
        if phase not in {Phase.PILOT, Phase.BENCHMARK}:
            raise PhaseError(f"scores are disabled in {phase.value} phase")
        raise PhaseError("score persistence is not implemented in this release")

    def add_campaign_plan(self, campaign_id: str, phase: Phase, payload: Mapping[str, Any]) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT OR REPLACE INTO campaign_plans VALUES(?,?,?,?)",
                (campaign_id, phase.value, self._json(payload), self._now()),
            )

    def rows(self, table: str) -> list[dict[str, Any]]:
        allowed = {"design_records", "smoke_campaigns", "smoke_records", "score_records", "campaign_plans"}
        if table not in allowed:
            raise ValidationError(f"unsupported table: {table}")
        return [dict(row) for row in self.connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    def counts(self) -> dict[str, int]:
        return {
            table: int(self.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in ("design_records", "smoke_campaigns", "smoke_records", "score_records", "campaign_plans")
        }


def open_store(path: Path, database_url: str | None = None) -> "BenchmarkStore":
    """Open PostgreSQL when configured, otherwise the lightweight SQLite backend."""
    if database_url:
        from .postgres import PostgresStore

        return PostgresStore(database_url)  # type: ignore[return-value]
    return BenchmarkStore(path)
