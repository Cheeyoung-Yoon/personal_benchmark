from __future__ import annotations

import os
import unittest

from personal_benchmark.core import Phase
from personal_benchmark.dashboard import dashboard_data
from personal_benchmark.errors import PhaseError
from personal_benchmark.postgres import PostgresStore


DATABASE_URL = os.environ.get("PBENCH_TEST_DATABASE_URL")


@unittest.skipUnless(DATABASE_URL, "Docker PostgreSQL integration URL is not configured")
class PostgresMockIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = PostgresStore(DATABASE_URL)
        self.store.reset_mock_data()

    def tearDown(self) -> None:
        self.store.close()

    def test_mock_records_obey_non_scoring_boundary(self) -> None:
        self.store.add_design_record(
            "mock-proposal", "proposal", {"synthetic": True}, agent_id="codex", brief_hash="mock-hash"
        )
        self.store.create_smoke_campaign("mock-campaign")
        self.store.add_smoke_record(
            {
                "smoke_id": "mock-smoke",
                "campaign_id": "mock-campaign",
                "profile_id": "sol",
                "provider_id": "fake",
                "requested_model_id": "fake-sol",
                "resolved_model_id": "fake-sol-exact",
                "provider_default_effort": "provider-default",
                "status": "SUCCESS",
                "artifact": {"synthetic": True},
            }
        )
        self.assertEqual(
            {
                "design_records": 1,
                "smoke_campaigns": 1,
                "smoke_records": 1,
                "score_records": 0,
                "campaign_plans": 0,
            },
            self.store.counts(),
        )
        with self.assertRaises(PhaseError):
            self.store.add_score_record(phase=Phase.SMOKE)

    def test_dashboard_reads_same_mock_postgres_rows(self) -> None:
        self.store.add_design_record("mock-design", "review", {"synthetic": True})
        data = dashboard_data(database_url=DATABASE_URL)
        self.assertEqual(self.store.counts(), data["counts"])
        self.assertEqual("mock-design", data["design"][0]["record_id"])


if __name__ == "__main__":
    unittest.main()

