"""PostgreSQL source-of-truth backend used by the Docker environment."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Mapping

from .canonical import redact
from .core import Phase, RunKind
from .errors import PhaseError, ValidationError


class PostgresStore:
    """API-compatible PostgreSQL implementation of the benchmark store.

    The import is intentionally local so documentation and lightweight local
    commands can still run without the PostgreSQL driver. Docker installs the
    declared `psycopg[binary]` runtime dependency.
    """

    def __init__(self, database_url: str):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise ValidationError(
                "PostgreSQL storage requires psycopg: install the project runtime dependencies"
            ) from exc
        self.database_url = database_url
        self.connection = psycopg.connect(database_url, row_factory=dict_row)
        self._jsonb = __import__("psycopg.types.json", fromlist=["Jsonb"]).Jsonb
        self._create_schema()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "PostgresStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    def _create_schema(self) -> None:
        statements = (
            """CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS design_records (
                record_id TEXT PRIMARY KEY, record_type TEXT NOT NULL,
                agent_id TEXT, brief_hash TEXT, payload_json JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS smoke_campaigns (
                campaign_id TEXT PRIMARY KEY,
                explicit_new_campaign BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS smoke_records (
                smoke_id TEXT PRIMARY KEY,
                campaign_id TEXT NOT NULL REFERENCES smoke_campaigns(campaign_id),
                profile_id TEXT NOT NULL, provider_id TEXT NOT NULL,
                requested_model_id TEXT NOT NULL, resolved_model_id TEXT,
                provider_default_effort TEXT,
                run_kind TEXT NOT NULL DEFAULT 'smoke' CHECK(run_kind='smoke'),
                scorable BOOLEAN NOT NULL DEFAULT FALSE CHECK(scorable=FALSE),
                leaderboard_eligible BOOLEAN NOT NULL DEFAULT FALSE CHECK(leaderboard_eligible=FALSE),
                quality_score DOUBLE PRECISION CHECK(quality_score IS NULL),
                status TEXT NOT NULL, elapsed_seconds DOUBLE PRECISION,
                usage_json JSONB, artifact_json JSONB, wire_hashes_json JSONB,
                events_json JSONB NOT NULL DEFAULT '[]'::jsonb, blocker TEXT,
                created_at TIMESTAMPTZ NOT NULL,
                UNIQUE(campaign_id, profile_id))""",
            """CREATE TABLE IF NOT EXISTS score_records (
                score_id TEXT PRIMARY KEY,
                run_kind TEXT NOT NULL CHECK(run_kind IN ('candidate','judge')),
                quality_score DOUBLE PRECISION NOT NULL,
                payload_json JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS campaign_plans (
                campaign_id TEXT PRIMARY KEY, phase TEXT NOT NULL,
                payload_json JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL)""",
        )
        with self.connection.transaction():
            with self.connection.cursor() as cursor:
                for statement in statements:
                    cursor.execute(statement)
                cursor.execute(
                    """INSERT INTO metadata(key,value) VALUES('schema_version','1')
                       ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value"""
                )

    def add_design_record(
        self,
        record_id: str,
        record_type: str,
        payload: Mapping[str, Any],
        *,
        agent_id: str | None = None,
        brief_hash: str | None = None,
    ) -> None:
        with self.connection.transaction():
            self.connection.execute(
                "INSERT INTO design_records VALUES(%s,%s,%s,%s,%s,%s)",
                (record_id, record_type, agent_id, brief_hash, self._jsonb(redact(payload)), self._now()),
            )

    def create_smoke_campaign(self, campaign_id: str, *, explicit_new_campaign: bool = False) -> None:
        with self.connection.transaction():
            self.connection.execute(
                "INSERT INTO smoke_campaigns VALUES(%s,%s,%s)",
                (campaign_id, explicit_new_campaign, self._now()),
            )

    def smoke_campaign_exists(self, campaign_id: str) -> bool:
        return self.connection.execute(
            "SELECT 1 FROM smoke_campaigns WHERE campaign_id=%s", (campaign_id,)
        ).fetchone() is not None

    def smoke_profiles(self, campaign_id: str) -> set[str]:
        rows = self.connection.execute(
            "SELECT profile_id FROM smoke_records WHERE campaign_id=%s", (campaign_id,)
        ).fetchall()
        return {str(row["profile_id"]) for row in rows}

    def add_smoke_record(self, record: Mapping[str, Any]) -> None:
        if record.get("run_kind", RunKind.SMOKE.value) != RunKind.SMOKE.value:
            raise ValidationError("smoke record run_kind must be smoke")
        if bool(record.get("scorable", False)) or record.get("quality_score") is not None:
            raise ValidationError("smoke records are never scorable and have no quality score")
        values = (
            record["smoke_id"], record["campaign_id"], record["profile_id"], record["provider_id"],
            record["requested_model_id"], record.get("resolved_model_id"),
            record.get("provider_default_effort"), RunKind.SMOKE.value, False, False, None,
            str(record["status"]), record.get("elapsed_seconds"),
            self._jsonb(redact(record["usage"])) if record.get("usage") is not None else None,
            self._jsonb(redact(record["artifact"])) if record.get("artifact") is not None else None,
            self._jsonb(redact(record["wire_hashes"])) if record.get("wire_hashes") is not None else None,
            self._jsonb(redact(record.get("events", []))), record.get("blocker"), self._now(),
        )
        with self.connection.transaction():
            self.connection.execute(
                """INSERT INTO smoke_records(
                    smoke_id,campaign_id,profile_id,provider_id,requested_model_id,
                    resolved_model_id,provider_default_effort,run_kind,scorable,
                    leaderboard_eligible,quality_score,status,elapsed_seconds,
                    usage_json,artifact_json,wire_hashes_json,events_json,blocker,created_at)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                values,
            )

    def add_score_record(self, *_: object, phase: Phase = Phase.DESIGN, **__: object) -> None:
        if phase not in {Phase.PILOT, Phase.BENCHMARK}:
            raise PhaseError(f"scores are disabled in {phase.value} phase")
        raise PhaseError("score persistence is not implemented in this release")

    def add_campaign_plan(self, campaign_id: str, phase: Phase, payload: Mapping[str, Any]) -> None:
        with self.connection.transaction():
            self.connection.execute(
                """INSERT INTO campaign_plans VALUES(%s,%s,%s,%s)
                   ON CONFLICT(campaign_id) DO UPDATE
                   SET phase=EXCLUDED.phase,payload_json=EXCLUDED.payload_json,created_at=EXCLUDED.created_at""",
                (campaign_id, phase.value, self._jsonb(redact(payload)), self._now()),
            )

    def rows(self, table: str) -> list[dict[str, Any]]:
        allowed = {"design_records", "smoke_campaigns", "smoke_records", "score_records", "campaign_plans"}
        if table not in allowed:
            raise ValidationError(f"unsupported table: {table}")
        return [dict(row) for row in self.connection.execute(f'SELECT * FROM "{table}" ORDER BY created_at')]

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for table in ("design_records", "smoke_campaigns", "smoke_records", "score_records", "campaign_plans"):
            row = self.connection.execute(f'SELECT COUNT(*) AS count FROM "{table}"').fetchone()
            result[table] = int(row["count"])
        return result

    def reset_mock_data(self) -> None:
        """Clear only benchmark tables; intended for the disposable Docker test DB."""
        with self.connection.transaction():
            self.connection.execute(
                "TRUNCATE smoke_records, smoke_campaigns, design_records, score_records, campaign_plans CASCADE"
            )

