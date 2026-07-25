"""Phase guard and smoke budget tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from personal_benchmark.core import Phase, RunKind
from personal_benchmark.errors import PhaseError, SmokeBudgetError, ValidationError
from personal_benchmark.phase import (
    FORBIDDEN_OPERATIONS,
    INITIAL_SMOKE_PROFILES,
    PERMITTED_PHASES,
    SMOKE_BUDGET_PER_CAMPAIGN,
    PhaseController,
    PhaseRecord,
    ensure_phase_allows_scoring,
)


class TestPhasePermissions(unittest.TestCase):
    def test_only_design_and_smoke_permitted(self) -> None:
        self.assertEqual(PERMITTED_PHASES, frozenset({Phase.DESIGN, Phase.SMOKE}))
        for phase in (Phase.RUBRIC, Phase.PILOT, Phase.BENCHMARK):
            self.assertNotIn(phase, PERMITTED_PHASES)

    def test_start_in_design(self) -> None:
        ctl = PhaseController(initial=Phase.DESIGN)
        self.assertEqual(ctl.phase, Phase.DESIGN)

    def test_cannot_start_in_forbidden_phase(self) -> None:
        for phase in (Phase.RUBRIC, Phase.PILOT, Phase.BENCHMARK):
            with self.assertRaises(PhaseError):
                PhaseController(initial=phase)

    def test_transition_design_smoke_ok(self) -> None:
        ctl = PhaseController()
        ctl.transition_to(Phase.SMOKE)
        self.assertEqual(ctl.phase, Phase.SMOKE)
        ctl.transition_to(Phase.DESIGN)
        self.assertEqual(ctl.phase, Phase.DESIGN)

    def test_transition_to_forbidden_raises(self) -> None:
        ctl = PhaseController()
        for phase in (Phase.RUBRIC, Phase.PILOT, Phase.BENCHMARK):
            with self.assertRaises(PhaseError):
                ctl.transition_to(phase)


class TestForbiddenOperations(unittest.TestCase):
    def setUp(self) -> None:
        self.ctl = PhaseController()

    def test_rubric_finalization(self) -> None:
        with self.assertRaises(PhaseError):
            self.ctl.finalize_rubric({"rubric": "x"})

    def test_candidate_run(self) -> None:
        with self.assertRaises(PhaseError):
            self.ctl.run_candidate(task_id="t1", model="sol")

    def test_judge_run(self) -> None:
        with self.assertRaises(PhaseError):
            self.ctl.run_judge(run_id="r1")

    def test_scores(self) -> None:
        with self.assertRaises(PhaseError):
            self.ctl.compute_scores()

    def test_pilot(self) -> None:
        with self.assertRaises(PhaseError):
            self.ctl.run_pilot()

    def test_audit_scoring(self) -> None:
        with self.assertRaises(PhaseError):
            self.ctl.audit_scoring()

    def test_leaderboard(self) -> None:
        with self.assertRaises(PhaseError):
            self.ctl.leaderboard()

    def test_require_operation_generic(self) -> None:
        for op in sorted(FORBIDDEN_OPERATIONS):
            with self.assertRaises(PhaseError, msg=op):
                self.ctl.require_operation(op)

    def test_ensure_phase_allows_scoring_blocked(self) -> None:
        with self.assertRaises(PhaseError):
            ensure_phase_allows_scoring(Phase.DESIGN)
        with self.assertRaises(PhaseError):
            ensure_phase_allows_scoring(Phase.SMOKE)
        with self.assertRaises(PhaseError):
            ensure_phase_allows_scoring(Phase.BENCHMARK)


class TestNonScoringIsolation(unittest.TestCase):
    def test_design_records_not_scorable(self) -> None:
        ctl = PhaseController()
        rec = ctl.record_design({"note": "brief draft"})
        self.assertFalse(rec.scorable)
        self.assertEqual(rec.kind, RunKind.DESIGN)
        self.assertEqual(ctl.all_scorable_records(), ())

        with self.assertRaises(PhaseError):
            ctl.insert_into_scoring(rec)

        with self.assertRaises(PhaseError):
            ctl.scoring.insert(rec)

        self.assertEqual(len(ctl.scoring), 0)

    def test_smoke_records_not_scorable(self) -> None:
        ctl = PhaseController()
        ctl.create_smoke_campaign("c1")
        rec = ctl.record_smoke("sol", {"ok": True}, campaign_id="c1")
        self.assertFalse(rec.scorable)
        self.assertEqual(rec.kind, RunKind.SMOKE)

        with self.assertRaises(PhaseError):
            ctl.insert_into_scoring(rec)

        # Mapping form also rejected
        with self.assertRaises(PhaseError):
            ctl.scoring.insert(
                {
                    "kind": "smoke",
                    "phase": "SMOKE",
                    "scorable": False,
                    "payload": {},
                }
            )

    def test_design_payload_cannot_enter_scores_via_mapping(self) -> None:
        ctl = PhaseController()
        with self.assertRaises(PhaseError):
            ctl.scoring.insert(
                {
                    "kind": "design",
                    "phase": "DESIGN",
                    "scorable": True,  # adversarial lie
                    "payload": {"score": 1.0},
                }
            )


class TestSmokeBudgetBoundary(unittest.TestCase):
    def test_seven_initial_profiles(self) -> None:
        self.assertEqual(SMOKE_BUDGET_PER_CAMPAIGN, 7)
        self.assertEqual(
            INITIAL_SMOKE_PROFILES,
            ("sol", "terra", "luna", "opus", "sonnet", "haiku", "grok-4.5"),
        )
        self.assertEqual(len(set(INITIAL_SMOKE_PROFILES)), 7)

    def test_one_call_each_succeeds(self) -> None:
        ctl = PhaseController()
        campaign = ctl.create_smoke_campaign("main")
        for profile in INITIAL_SMOKE_PROFILES:
            rec = ctl.record_smoke(profile, {"n": profile}, campaign_id="main")
            self.assertEqual(rec.profile, profile)
            self.assertFalse(rec.scorable)
        status = ctl.smoke_budget_status("main")
        self.assertEqual(status["remaining"], [])
        self.assertEqual(set(status["used"]), set(INITIAL_SMOKE_PROFILES))
        self.assertTrue(campaign.is_exhausted())

    def test_duplicate_profile_blocked(self) -> None:
        ctl = PhaseController()
        ctl.create_smoke_campaign("main")
        ctl.record_smoke("sol", campaign_id="main")
        with self.assertRaises(SmokeBudgetError) as ctx:
            ctl.record_smoke("sol", campaign_id="main")
        self.assertIn("duplicate", str(ctx.exception).lower())

    def test_eighth_call_blocked(self) -> None:
        ctl = PhaseController()
        ctl.create_smoke_campaign("main")
        for profile in INITIAL_SMOKE_PROFILES:
            ctl.record_smoke(profile, campaign_id="main")
        # Unknown extra profile
        with self.assertRaises(SmokeBudgetError):
            ctl.record_smoke("extra-model", campaign_id="main")
        # Duplicate also blocked
        with self.assertRaises(SmokeBudgetError):
            ctl.record_smoke("sol", campaign_id="main")

    def test_new_campaign_required_for_more_calls(self) -> None:
        ctl = PhaseController()
        ctl.create_smoke_campaign("campaign-a")
        for profile in INITIAL_SMOKE_PROFILES:
            ctl.record_smoke(profile, campaign_id="campaign-a")

        with self.assertRaises(SmokeBudgetError):
            ctl.record_smoke("sol", campaign_id="campaign-a")

        # Explicit new distinctly identified campaign unlocks budget again
        ctl.create_smoke_campaign("campaign-b")
        rec = ctl.record_smoke("sol", campaign_id="campaign-b")
        self.assertEqual(rec.campaign_id, "campaign-b")
        self.assertEqual(rec.profile, "sol")

    def test_duplicate_campaign_id_rejected(self) -> None:
        ctl = PhaseController()
        ctl.create_smoke_campaign("same")
        with self.assertRaises(ValidationError):
            ctl.create_smoke_campaign("same")

    def test_lazy_default_campaign(self) -> None:
        ctl = PhaseController()
        rec = ctl.record_smoke("terra", {"lazy": True})
        self.assertEqual(rec.campaign_id, "smoke-initial")
        self.assertEqual(ctl.phase, Phase.SMOKE)

    def test_persistence_roundtrip_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phase-state.json"
            ctl = PhaseController(state_path=path)
            ctl.create_smoke_campaign("p1")
            ctl.record_smoke("haiku", campaign_id="p1")
            self.assertTrue(path.is_file())
            data = path.read_text(encoding="utf-8")
            self.assertIn("haiku", data)
            self.assertIn("SMOKE", data)


class TestPhaseRecordFlags(unittest.TestCase):
    def test_phase_record_scorable_default_false(self) -> None:
        rec = PhaseRecord(
            record_id="r1",
            kind=RunKind.SMOKE,
            phase=Phase.SMOKE,
            profile="sol",
            campaign_id="c",
            payload={},
            created_at=0.0,
        )
        self.assertFalse(rec.scorable)
        prim = rec.to_primitive()
        self.assertFalse(prim["scorable"])


if __name__ == "__main__":
    unittest.main()
