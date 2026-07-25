from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from personal_benchmark.exports import export_snapshot
from personal_benchmark.storage import BenchmarkStore


class SnapshotAgreementTests(unittest.TestCase):
    def test_mock_source_and_canonical_snapshot_agree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with BenchmarkStore(root / "state.sqlite") as store:
                store.add_design_record("mock-design", "proposal", {"synthetic": True}, agent_id="codex")
                store.create_smoke_campaign("mock-smoke")
                store.add_smoke_record(
                    {
                        "smoke_id": "mock-result",
                        "campaign_id": "mock-smoke",
                        "profile_id": "sol",
                        "provider_id": "fake",
                        "requested_model_id": "fake-sol",
                        "resolved_model_id": "fake-sol-exact",
                        "status": "SUCCESS",
                        "artifact": {"synthetic": True},
                    }
                )
                manifest = export_snapshot(store, root / "snapshot")
            self.assertEqual(1, manifest["tables"]["design_records"]["rows"])
            self.assertEqual(1, manifest["tables"]["smoke_records"]["rows"])


if __name__ == "__main__":
    unittest.main()

