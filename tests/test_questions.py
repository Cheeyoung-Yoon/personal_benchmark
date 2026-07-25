import dataclasses
import unittest

from personal_benchmark.errors import ValidationError
from personal_benchmark.questions import (
    NO_ADDITIONAL_INFORMATION,
    OracleAnswer,
    QuestionExchange,
    TaskOracleRouter,
    normalize_question,
)


class NormalizeQuestionTests(unittest.TestCase):
    def test_collapses_case_punctuation_and_whitespace(self):
        self.assertEqual(
            normalize_question("  What TIME does   it start?! "),
            normalize_question("what time does it start"),
        )

    def test_distinct_questions_stay_distinct(self):
        self.assertNotEqual(
            normalize_question("what time does it start"),
            normalize_question("what time does it end"),
        )

    def test_rejects_non_string(self):
        with self.assertRaises(ValidationError):
            normalize_question(123)  # type: ignore[arg-type]


class TaskOracleRouterTests(unittest.TestCase):
    def setUp(self):
        self.router = TaskOracleRouter(
            task_id="task-42",
            qa_pairs={
                "What format should the output be in?": "Return a single JSON object.",
                "Should I include tests?": "Yes, include unit tests for new logic.",
            },
        )

    def test_equivalent_normalized_questions_receive_equivalent_answers(self):
        first = self.router.ask("What format should the output be in?")
        second = self.router.ask("  what FORMAT should the output be in   ")
        third = self.router.ask("what format should the output be in")
        self.assertEqual(first.answer, second.answer)
        self.assertEqual(first.answer, third.answer)
        self.assertEqual(first.normalized_question, second.normalized_question)
        self.assertTrue(first.matched and second.matched and third.matched)

    def test_unknown_question_gets_fixed_no_additional_information_response(self):
        exchange = self.router.ask("What is the meaning of life?")
        self.assertFalse(exchange.matched)
        self.assertEqual(exchange.answer, NO_ADDITIONAL_INFORMATION)

        other_unknown = self.router.ask("Completely different unknown question")
        self.assertEqual(exchange.answer, other_unknown.answer)

    def test_exchange_is_observational_and_carries_timing_and_usage(self):
        exchange = self.router.ask(
            "Should I include tests?",
            elapsed_seconds=1.25,
            usage={"input_tokens": 12, "output_tokens": 8},
        )
        self.assertEqual(exchange.elapsed_seconds, 1.25)
        self.assertEqual(exchange.usage, {"input_tokens": 12, "output_tokens": 8})
        self.assertEqual(exchange.task_id, "task-42")

    def test_no_score_reward_or_penalty_field_exists_anywhere(self):
        forbidden_substrings = ("score", "reward", "penalt")
        for cls in (OracleAnswer, QuestionExchange):
            field_names = {f.name.lower() for f in dataclasses.fields(cls)}
            for name in field_names:
                for forbidden in forbidden_substrings:
                    self.assertNotIn(
                        forbidden, name,
                        msg=f"{cls.__name__}.{name} looks like a score/reward/penalty field",
                    )

    def test_asking_or_not_asking_does_not_change_available_answer(self):
        # Asking twice, or not asking at all, must not change what a later
        # ask() call returns -- there is nothing stateful to reward or decay.
        first_ask = self.router.ask("Should I include tests?")
        second_ask = self.router.ask("Should I include tests?")
        self.assertEqual(first_ask.answer, second_ask.answer)

    def test_router_rejects_conflicting_answers_for_equivalent_questions(self):
        with self.assertRaises(ValidationError):
            TaskOracleRouter(
                task_id="task-conflict",
                qa_pairs={
                    "Should I include tests?": "Yes.",
                    "should I INCLUDE tests": "No.",
                },
            )

    def test_router_is_frozen_after_construction(self):
        with self.assertRaises(ValidationError):
            self.router.new_attribute = "nope"  # type: ignore[attr-defined]

    def test_router_requires_task_id(self):
        with self.assertRaises(ValidationError):
            TaskOracleRouter(task_id="", qa_pairs={})

    def test_known_questions_are_normalized_and_sorted(self):
        known = self.router.known_questions()
        self.assertEqual(known, tuple(sorted(known)))
        self.assertIn(normalize_question("Should I include tests?"), known)


if __name__ == "__main__":
    unittest.main()
