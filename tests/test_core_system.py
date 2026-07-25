from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from personal_benchmark.bootstrap import initialize_project
from personal_benchmark.campaign import CampaignPlan, estimate_campaign
from personal_benchmark.canonical import content_hash, redact, tree_hash
from personal_benchmark.cli import main
from personal_benchmark.core import Phase
from personal_benchmark.errors import PhaseError, SmokeBudgetError, ValidationError
from personal_benchmark.registries import ModelProfile, ProjectRegistries, ProviderRecord
from personal_benchmark.storage import BenchmarkStore
from personal_benchmark.smoke import run_smoke_campaign


class RegistryTests(unittest.TestCase):
    def test_provider_and_model_additions_do_not_change_content_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            registries = ProjectRegistries(Path(temporary))
            registries.taxonomy.add("v1", {"taxonomy": "fixed"})
            registries.tasks.add("task-1", {"task": "fixed"})
            before = registries.invariant_hashes()
            registries.add_provider(ProviderRecord("sample", "fake"))
            self.assertEqual(before, registries.invariant_hashes())
            registries.add_model(ModelProfile("sample-model", "sample", "model"))
            self.assertEqual(before, registries.invariant_hashes())

    def test_tree_hash_changes_on_bytes_not_enumeration_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "b").write_text("2", encoding="utf-8")
            (root / "a").write_text("1", encoding="utf-8")
            first = tree_hash(root)
            (root / "a").write_text("changed", encoding="utf-8")
            self.assertNotEqual(first, tree_hash(root))


class StorageTests(unittest.TestCase):
    def test_design_and_smoke_never_enter_scoring(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with BenchmarkStore(Path(temporary) / "state.sqlite") as store:
                store.add_design_record("d1", "proposal", {"text": "neutral"}, agent_id="codex")
                store.create_smoke_campaign("c1")
                store.add_smoke_record(
                    {
                        "smoke_id": "s1",
                        "campaign_id": "c1",
                        "profile_id": "sol",
                        "provider_id": "codex",
                        "requested_model_id": "model",
                        "status": "SUCCESS",
                    }
                )
                self.assertEqual(0, store.counts()["score_records"])
                with self.assertRaises(PhaseError):
                    store.add_score_record(phase=Phase.SMOKE)

    def test_smoke_quality_score_rejected_before_sql(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with BenchmarkStore(Path(temporary) / "state.sqlite") as store:
                store.create_smoke_campaign("c1")
                with self.assertRaises(ValidationError):
                    store.add_smoke_record(
                        {
                            "smoke_id": "s1",
                            "campaign_id": "c1",
                            "profile_id": "sol",
                            "provider_id": "codex",
                            "requested_model_id": "model",
                            "status": "SUCCESS",
                            "quality_score": 1,
                        }
                    )

    def test_credentials_are_redacted(self) -> None:
        value = redact({"api_key": "sk-supersecretvalue", "event": "Bearer abcdefghijklmnop"})
        self.assertEqual("[REDACTED]", value["api_key"])
        self.assertNotIn("abcdefghijklmnop", value["event"])


class CampaignTests(unittest.TestCase):
    def test_future_matrix_is_945(self) -> None:
        plan = CampaignPlan(
            "future",
            Phase.BENCHMARK,
            tuple(f"task-{index}" for index in range(15)),
            ("sol", "terra", "luna", "opus", "sonnet", "haiku", "grok-4.5"),
        )
        self.assertEqual(945, plan.candidate_run_count)
        estimate = estimate_campaign(
            plan,
            {profile: {"estimated_cost_per_run": 1, "estimated_seconds_per_run": 2} for profile in plan.model_profile_ids},
        )
        self.assertEqual(945.0, estimate["estimated_cost"])


class CliTests(unittest.TestCase):
    def test_future_commands_fail_with_phase_error(self) -> None:
        for command in ("rubric", "run", "judge", "audit", "pilot", "leaderboard"):
            error = io.StringIO()
            with redirect_stderr(error):
                code = main([command])
            self.assertEqual(2, code)
            self.assertIn("PhaseError", error.getvalue())

    def test_init_creates_seven_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = io.StringIO()
            with redirect_stdout(output):
                code = main(["--project", temporary, "init"])
            self.assertEqual(0, code)
            self.assertEqual(7, json.loads(output.getvalue())["models"])


class SmokeIntegrationTests(unittest.TestCase):
    def test_fake_provider_runs_exactly_seven_and_blocks_eighth(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize_project(root)
            with BenchmarkStore(root / "state.sqlite") as store:
                report = run_smoke_campaign(
                    project_root=root,
                    store=store,
                    campaign_id="initial-seven",
                    fake=True,
                )
                self.assertEqual(7, len(report["results"]))
                self.assertEqual([], report["remaining_profiles"])
                self.assertEqual(1, len({r["wire_hashes"]["merkle_root"] for r in report["results"]}))
                self.assertTrue(all(r["scorable"] is False for r in report["results"]))
                self.assertTrue(all(r["quality_score"] is None for r in report["results"]))
                with self.assertRaises(SmokeBudgetError):
                    run_smoke_campaign(
                        project_root=root,
                        store=store,
                        campaign_id="initial-seven",
                        profile_ids=("sol",),
                        fake=True,
                    )


if __name__ == "__main__":
    unittest.main()
