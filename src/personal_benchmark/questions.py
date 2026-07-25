"""Frozen, task-specific oracle router for natural clarifying questions.

A candidate is always free to ask a natural-language clarifying question
mid-task. This module answers such questions from a fixed, per-task table
that is frozen at construction time: equivalent (normalized) questions
always receive the identical answer, and any question outside the table
gets a fixed "no additional information" response rather than an invented
one.

Every exchange is purely observational. It carries timing and usage
telemetry for later analysis, but there is no score, reward, or penalty
field anywhere in this module -- asking a question, or not, never affects
success criteria.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from .errors import ValidationError

NO_ADDITIONAL_INFORMATION_TEXT = (
    "No additional information is available for this task. Proceed using the "
    "materials already provided."
)

_WHITESPACE_RE = re.compile(r"\s+")
_PUNCTUATION_RE = re.compile(r"[^\w\s]", re.UNICODE)


def normalize_question(question: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace.

    Two questions that differ only in case, punctuation, or spacing
    normalize to the same key and therefore receive the same answer.
    """
    if not isinstance(question, str):
        raise ValidationError("question must be a string")
    lowered = question.strip().lower()
    no_punctuation = _PUNCTUATION_RE.sub("", lowered)
    return _WHITESPACE_RE.sub(" ", no_punctuation).strip()


@dataclass(frozen=True)
class OracleAnswer:
    text: str


NO_ADDITIONAL_INFORMATION = OracleAnswer(text=NO_ADDITIONAL_INFORMATION_TEXT)


@dataclass(frozen=True)
class QuestionExchange:
    task_id: str
    raw_question: str
    normalized_question: str
    answer: OracleAnswer
    matched: bool
    elapsed_seconds: float | None = None
    usage: Mapping[str, int] | None = None


class TaskOracleRouter:
    """A frozen, per-task table mapping normalized question -> answer.

    The answer table is fixed entirely at construction time; nothing on
    this class mutates it afterward, and any attempt to assign a new
    attribute post-construction raises :class:`ValidationError`.
    """

    def __init__(self, task_id: str, qa_pairs: Mapping[str, str]):
        if not task_id:
            raise ValidationError("task_id is required")
        table: dict[str, OracleAnswer] = {}
        for question, answer_text in qa_pairs.items():
            key = normalize_question(question)
            if key in table and table[key].text != answer_text:
                raise ValidationError(
                    f"question {question!r} normalizes to a key already bound to a "
                    "different answer; equivalent questions must share one answer"
                )
            table[key] = OracleAnswer(text=answer_text)
        object.__setattr__(self, "_task_id", task_id)
        object.__setattr__(self, "_table", MappingProxyType(table))
        object.__setattr__(self, "_frozen", True)

    def __setattr__(self, name: str, value: object) -> None:
        if getattr(self, "_frozen", False):
            raise ValidationError("TaskOracleRouter is frozen after construction")
        object.__setattr__(self, name, value)

    @property
    def task_id(self) -> str:
        return self._task_id

    def known_questions(self) -> tuple[str, ...]:
        return tuple(sorted(self._table))

    def ask(
        self,
        question: str,
        *,
        elapsed_seconds: float | None = None,
        usage: Mapping[str, int] | None = None,
    ) -> QuestionExchange:
        normalized = normalize_question(question)
        matched = normalized in self._table
        answer = self._table.get(normalized, NO_ADDITIONAL_INFORMATION)
        return QuestionExchange(
            task_id=self._task_id,
            raw_question=question,
            normalized_question=normalized,
            answer=answer,
            matched=matched,
            elapsed_seconds=elapsed_seconds,
            usage=usage,
        )


__all__ = [
    "NO_ADDITIONAL_INFORMATION_TEXT",
    "NO_ADDITIONAL_INFORMATION",
    "normalize_question",
    "OracleAnswer",
    "QuestionExchange",
    "TaskOracleRouter",
]
