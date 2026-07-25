"""Provider-free task registry with stable hashing and freeze semantics.

Tasks are independent of providers and models. Freezing seals the manifest;
provider or model registration must leave task (and taxonomy) hashes unchanged.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, MutableMapping, Sequence

from personal_benchmark.core import CanonicalRequest, primitive
from personal_benchmark.errors import FreezeError, ValidationError


# ---------------------------------------------------------------------------
# Hash helpers (stdlib, deterministic)
# ---------------------------------------------------------------------------


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        primitive(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def component_hash(value: Any) -> str:
    return sha256_hex(_canonical_json_bytes(value))


# ---------------------------------------------------------------------------
# Task dataclasses (provider-free)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PromptVariant:
    """A single prompt wording variant (solid / unsolid / shaky)."""

    label: str
    messages: tuple[Mapping[str, Any], ...]

    def to_primitive(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "messages": [dict(m) for m in self.messages],
        }


@dataclass(frozen=True)
class TaskFixture:
    """Named fixture file or inline payload referenced by a task."""

    name: str
    path: str | None = None
    content_hash: str | None = None
    media_type: str | None = None
    inline: Mapping[str, Any] | None = None

    def to_primitive(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "content_hash": self.content_hash,
            "media_type": self.media_type,
            "inline": dict(self.inline) if self.inline is not None else None,
        }


@dataclass(frozen=True)
class ArtifactSpec:
    """Expected artifact contract for a task run."""

    name: str
    media_type: str
    required: bool = True
    schema_ref: str | None = None

    def to_primitive(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "media_type": self.media_type,
            "required": self.required,
            "schema_ref": self.schema_ref,
        }


@dataclass(frozen=True)
class ValidatorSpec:
    """Declarative validator reference (implementation lives outside providers)."""

    name: str
    kind: str
    params: Mapping[str, Any] = field(default_factory=dict)

    def to_primitive(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "params": dict(self.params),
        }


@dataclass(frozen=True)
class Task:
    """Provider-free task definition.

    Contains canonical prompts, solid/unsolid/shaky variants, fixtures, oracle
    answers, required capabilities, artifact contract, validators, and an
    optional future rubric reference (opaque id only — not the rubric body).
    """

    task_id: str
    title: str
    domain: str
    canonical_messages: tuple[Mapping[str, Any], ...]
    solid: PromptVariant
    unsolid: PromptVariant
    shaky: PromptVariant
    fixtures: tuple[TaskFixture, ...] = ()
    oracle_answer: Mapping[str, Any] = field(default_factory=dict)
    capabilities: tuple[str, ...] = ()
    artifact_contract: tuple[ArtifactSpec, ...] = ()
    validators: tuple[ValidatorSpec, ...] = ()
    tools: tuple[Mapping[str, Any], ...] = ()
    task_parameters: Mapping[str, Any] = field(default_factory=dict)
    rubric_ref: str | None = None  # opaque future reference only
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_primitive(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "domain": self.domain,
            "canonical_messages": [dict(m) for m in self.canonical_messages],
            "solid": self.solid.to_primitive(),
            "unsolid": self.unsolid.to_primitive(),
            "shaky": self.shaky.to_primitive(),
            "fixtures": [f.to_primitive() for f in self.fixtures],
            "oracle_answer": dict(self.oracle_answer),
            "capabilities": list(self.capabilities),
            "artifact_contract": [a.to_primitive() for a in self.artifact_contract],
            "validators": [v.to_primitive() for v in self.validators],
            "tools": [dict(t) for t in self.tools],
            "task_parameters": dict(self.task_parameters),
            "rubric_ref": self.rubric_ref,
            "metadata": dict(self.metadata),
        }

    def canonical_bytes(self) -> bytes:
        """Stable canonical JSON bytes for the whole task."""
        return _canonical_json_bytes(self.to_primitive())

    def component_hashes(self) -> dict[str, str]:
        """Per-component SHA-256 digests."""
        p = self.to_primitive()
        return {
            "canonical_messages": component_hash(p["canonical_messages"]),
            "solid": component_hash(p["solid"]),
            "unsolid": component_hash(p["unsolid"]),
            "shaky": component_hash(p["shaky"]),
            "fixtures": component_hash(p["fixtures"]),
            "oracle_answer": component_hash(p["oracle_answer"]),
            "capabilities": component_hash(p["capabilities"]),
            "artifact_contract": component_hash(p["artifact_contract"]),
            "validators": component_hash(p["validators"]),
            "tools": component_hash(p["tools"]),
            "task_parameters": component_hash(p["task_parameters"]),
            "rubric_ref": component_hash(p["rubric_ref"]),
        }

    def merkle_root(self) -> str:
        """Merkle root over ordered component hashes plus identity fields."""
        components = self.component_hashes()
        order = (
            "canonical_messages",
            "solid",
            "unsolid",
            "shaky",
            "fixtures",
            "oracle_answer",
            "capabilities",
            "artifact_contract",
            "validators",
            "tools",
            "task_parameters",
            "rubric_ref",
        )
        identity = component_hash(
            {
                "task_id": self.task_id,
                "title": self.title,
                "domain": self.domain,
            }
        )
        joined = (identity + "".join(components[k] for k in order)).encode("ascii")
        return sha256_hex(joined)

    def content_hash(self) -> str:
        return sha256_hex(self.canonical_bytes())

    def to_canonical_request(
        self, *, variant: str = "canonical"
    ) -> CanonicalRequest:
        """Build an opaque :class:`CanonicalRequest` (no rubric body)."""
        if variant == "canonical":
            messages = self.canonical_messages
        elif variant == "solid":
            messages = self.solid.messages
        elif variant == "unsolid":
            messages = self.unsolid.messages
        elif variant == "shaky":
            messages = self.shaky.messages
        else:
            raise ValidationError(f"unknown prompt variant: {variant}")

        fixture_manifest = {
            f.name: {
                "path": f.path,
                "content_hash": f.content_hash,
                "media_type": f.media_type,
            }
            for f in self.fixtures
        }
        artifact_contract = {
            a.name: a.to_primitive() for a in self.artifact_contract
        }
        return CanonicalRequest(
            messages=tuple(dict(m) for m in messages),
            tools=tuple(dict(t) for t in self.tools),
            task_parameters=dict(self.task_parameters),
            fixture_manifest=fixture_manifest,
            artifact_contract=artifact_contract,
        )


def task_from_mapping(data: Mapping[str, Any]) -> Task:
    """Deserialize a task from a mapping (schema-shaped)."""
    def _messages(value: Any) -> tuple[Mapping[str, Any], ...]:
        if not value:
            return ()
        return tuple(dict(m) for m in value)

    def _variant(key: str, default_label: str) -> PromptVariant:
        raw = data.get(key) or {}
        if isinstance(raw, Mapping) and "messages" in raw:
            return PromptVariant(
                label=str(raw.get("label", default_label)),
                messages=_messages(raw.get("messages")),
            )
        # Allow shorthand: list of messages
        if isinstance(raw, (list, tuple)):
            return PromptVariant(label=default_label, messages=_messages(raw))
        return PromptVariant(label=default_label, messages=())

    fixtures = tuple(
        TaskFixture(
            name=str(f.get("name", f"fixture-{i}")),
            path=f.get("path"),
            content_hash=f.get("content_hash"),
            media_type=f.get("media_type"),
            inline=f.get("inline"),
        )
        for i, f in enumerate(data.get("fixtures") or [])
    )
    artifacts = tuple(
        ArtifactSpec(
            name=str(a.get("name", f"artifact-{i}")),
            media_type=str(a.get("media_type", "application/octet-stream")),
            required=bool(a.get("required", True)),
            schema_ref=a.get("schema_ref"),
        )
        for i, a in enumerate(data.get("artifact_contract") or [])
    )
    validators = tuple(
        ValidatorSpec(
            name=str(v.get("name", f"validator-{i}")),
            kind=str(v.get("kind", "exact")),
            params=dict(v.get("params") or {}),
        )
        for i, v in enumerate(data.get("validators") or [])
    )
    task_id = str(data.get("task_id") or data.get("id") or "")
    if not task_id:
        raise ValidationError("task_id is required")
    return Task(
        task_id=task_id,
        title=str(data.get("title", task_id)),
        domain=str(data.get("domain", "unspecified")),
        canonical_messages=_messages(data.get("canonical_messages") or data.get("messages")),
        solid=_variant("solid", "solid"),
        unsolid=_variant("unsolid", "unsolid"),
        shaky=_variant("shaky", "shaky"),
        fixtures=fixtures,
        oracle_answer=dict(data.get("oracle_answer") or {}),
        capabilities=tuple(str(c) for c in (data.get("capabilities") or ())),
        artifact_contract=artifacts,
        validators=validators,
        tools=_messages(data.get("tools")),  # same shape helper
        task_parameters=dict(data.get("task_parameters") or {}),
        rubric_ref=data.get("rubric_ref"),
        metadata=dict(data.get("metadata") or {}),
    )


# ---------------------------------------------------------------------------
# Task registry + freeze
# ---------------------------------------------------------------------------


@dataclass
class TaskManifest:
    """Frozen snapshot of the task registry."""

    version: str
    task_ids: tuple[str, ...]
    task_hashes: Mapping[str, str]
    merkle_root: str
    content_hash: str
    frozen: bool = True

    def to_primitive(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "task_ids": list(self.task_ids),
            "task_hashes": dict(self.task_hashes),
            "merkle_root": self.merkle_root,
            "content_hash": self.content_hash,
            "frozen": self.frozen,
        }


@dataclass
class TaskRegistry:
    """Provider-free task store with freeze and immutability checks."""

    root: Path | None = None
    _tasks: MutableMapping[str, Task] = field(default_factory=dict)
    _manifest: TaskManifest | None = None
    _taxonomy_hash: str | None = None

    def __post_init__(self) -> None:
        if self.root is not None:
            self.root = Path(self.root)
            self.root.mkdir(parents=True, exist_ok=True)

    # -- taxonomy hash coupling (read-only reference) -----------------------

    def bind_taxonomy_hash(self, taxonomy_hash: str) -> None:
        """Record taxonomy content hash; providers must not change it either."""
        if self.is_frozen and self._taxonomy_hash is not None:
            if taxonomy_hash != self._taxonomy_hash:
                raise FreezeError("cannot rebind taxonomy hash after freeze")
        self._taxonomy_hash = taxonomy_hash

    @property
    def taxonomy_hash(self) -> str | None:
        return self._taxonomy_hash

    # -- mutation ------------------------------------------------------------

    @property
    def is_frozen(self) -> bool:
        return self._manifest is not None and self._manifest.frozen

    def add(self, task: Task) -> None:
        if self.is_frozen:
            raise FreezeError("task registry is frozen; cannot add tasks")
        if task.task_id in self._tasks:
            raise ValidationError(f"duplicate task_id: {task.task_id}")
        self._tasks[task.task_id] = task
        self._persist_task(task)

    def get(self, task_id: str) -> Task:
        if task_id not in self._tasks:
            raise ValidationError(f"unknown task_id: {task_id}")
        return self._tasks[task_id]

    def list_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._tasks))

    def _persist_task(self, task: Task) -> None:
        if self.root is None:
            return
        path = self.root / f"{task.task_id}.json"
        path.write_text(
            json.dumps(task.to_primitive(), indent=2, sort_keys=True, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )

    # -- hashing -------------------------------------------------------------

    def task_hashes(self) -> dict[str, str]:
        return {tid: self._tasks[tid].content_hash() for tid in sorted(self._tasks)}

    def registry_merkle_root(self) -> str:
        hashes = self.task_hashes()
        if not hashes:
            return sha256_hex(b"")
        joined = "".join(hashes[k] for k in sorted(hashes)).encode("ascii")
        return sha256_hex(joined)

    def content_hash(self) -> str:
        payload = {
            "tasks": {tid: self._tasks[tid].to_primitive() for tid in sorted(self._tasks)},
            "taxonomy_hash": self._taxonomy_hash,
        }
        return component_hash(payload)

    # -- freeze / verify -----------------------------------------------------

    def freeze(self, *, version: str = "1") -> TaskManifest:
        if not self._tasks:
            raise FreezeError("cannot freeze an empty task registry")
        if self.is_frozen:
            raise FreezeError("task registry already frozen")
        hashes = self.task_hashes()
        manifest = TaskManifest(
            version=version,
            task_ids=tuple(sorted(hashes)),
            task_hashes=hashes,
            merkle_root=self.registry_merkle_root(),
            content_hash=self.content_hash(),
            frozen=True,
        )
        self._manifest = manifest
        if self.root is not None:
            path = self.root / "manifest.json"
            path.write_text(
                json.dumps(manifest.to_primitive(), indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        return manifest

    @property
    def manifest(self) -> TaskManifest | None:
        return self._manifest

    def verify_immutable(self) -> None:
        """Raise FreezeError if current content diverges from frozen manifest."""
        if self._manifest is None or not self._manifest.frozen:
            raise FreezeError("task registry is not frozen")
        current_hashes = self.task_hashes()
        if current_hashes != dict(self._manifest.task_hashes):
            raise FreezeError("task content hashes diverged from frozen manifest")
        if self.registry_merkle_root() != self._manifest.merkle_root:
            raise FreezeError("task merkle root diverged from frozen manifest")
        if self.content_hash() != self._manifest.content_hash:
            raise FreezeError("task registry content hash diverged from frozen manifest")

    def assert_hash_unchanged(self, expected_content_hash: str, *, label: str = "task") -> None:
        """Used after provider/model registration to prove invariance."""
        actual = self.content_hash()
        if actual != expected_content_hash:
            raise FreezeError(
                f"{label} content hash changed: expected {expected_content_hash}, got {actual}"
            )

    def assert_taxonomy_unchanged(self, expected: str) -> None:
        if self._taxonomy_hash != expected:
            raise FreezeError(
                f"taxonomy hash changed: expected {expected}, got {self._taxonomy_hash}"
            )


def make_example_task(
    task_id: str = "example.echo",
    *,
    domain: str = "implementation",
    capabilities: Sequence[str] = ("text",),
) -> Task:
    """Small deterministic task used by integrity tests."""
    messages = (
        {"role": "user", "content": "Echo the token: BENCHMARK-OK"},
    )
    return Task(
        task_id=task_id,
        title="Echo token",
        domain=domain,
        canonical_messages=messages,
        solid=PromptVariant(
            label="solid",
            messages=({"role": "user", "content": "Echo the token: BENCHMARK-OK"},),
        ),
        unsolid=PromptVariant(
            label="unsolid",
            messages=(
                {
                    "role": "user",
                    "content": "Please return the exact token string BENCHMARK-OK.",
                },
            ),
        ),
        shaky=PromptVariant(
            label="shaky",
            messages=(
                {
                    "role": "user",
                    "content": "What token should you echo in this exercise?",
                },
            ),
        ),
        fixtures=(
            TaskFixture(
                name="token",
                content_hash=component_hash("BENCHMARK-OK"),
                media_type="text/plain",
                inline={"token": "BENCHMARK-OK"},
            ),
        ),
        oracle_answer={"token": "BENCHMARK-OK"},
        capabilities=tuple(capabilities),
        artifact_contract=(
            ArtifactSpec(name="response", media_type="text/plain", required=True),
        ),
        validators=(
            ValidatorSpec(name="exact_token", kind="contains", params={"needle": "BENCHMARK-OK"}),
        ),
        tools=(),
        task_parameters={"temperature": 0},
        rubric_ref=None,
        metadata={"source": "test"},
    )


__all__ = [
    "PromptVariant",
    "TaskFixture",
    "ArtifactSpec",
    "ValidatorSpec",
    "Task",
    "TaskManifest",
    "TaskRegistry",
    "task_from_mapping",
    "make_example_task",
    "component_hash",
    "sha256_hex",
]
