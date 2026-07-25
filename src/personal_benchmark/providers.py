"""Provider boundary: opaque canonical requests, adapters, and wire audit.

Providers receive only :class:`~personal_benchmark.core.CanonicalRequest` and
never rubric or success criteria. Translations are audited for mutation of
task content. Capability mismatches are hard failures with fixed semantics.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, MutableMapping, Sequence

from personal_benchmark.core import (
    CanonicalRequest,
    CapabilityFailure,
    ProviderExecution,
    ResultStatus,
    primitive,
)
from personal_benchmark.errors import (
    ProviderError,
    ValidationError,
    WireAuditError,
)

ENTRY_POINT_GROUP = "personal_benchmark.providers"

# Built-in ACP / structured-CLI adapter names used by the harness.
BUILTIN_PROVIDER_IDS = ("codex", "claude", "grok", "fake")

_HASH_COMPONENTS = (
    "messages",
    "tools",
    "task_parameters",
    "fixture_manifest",
    "artifact_contract",
)


# ---------------------------------------------------------------------------
# Deterministic hashing of opaque requests
# ---------------------------------------------------------------------------


def _canonical_json_bytes(value: Any) -> bytes:
    """Stable JSON encoding used for all content hashes."""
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


def canonical_request_hashes(request: CanonicalRequest) -> dict[str, str]:
    """SHA-256 hashes for each opaque request component (pre-translation)."""
    return {
        "messages": component_hash(request.messages),
        "tools": component_hash(request.tools),
        "task_parameters": component_hash(request.task_parameters),
        "fixture_manifest": component_hash(request.fixture_manifest),
        "artifact_contract": component_hash(request.artifact_contract),
    }


def request_merkle_root(request: CanonicalRequest) -> str:
    """Merkle-style root over ordered component hashes."""
    hashes = canonical_request_hashes(request)
    joined = "".join(hashes[name] for name in _HASH_COMPONENTS).encode("ascii")
    return sha256_hex(joined)


def request_content_hash(request: CanonicalRequest) -> str:
    """Single content hash of the full canonical request."""
    return component_hash(
        {
            "messages": list(request.messages),
            "tools": list(request.tools),
            "task_parameters": dict(request.task_parameters),
            "fixture_manifest": dict(request.fixture_manifest),
            "artifact_contract": dict(request.artifact_contract),
        }
    )


# ---------------------------------------------------------------------------
# Conservative YAML subset (stdlib only; JSON is valid input)
# ---------------------------------------------------------------------------


def load_yaml_subset(text: str) -> Any:
    """Parse a conservative YAML subset without PyYAML.

    Supported:
    - Full JSON documents (JSON is valid YAML 1.2)
    - Nested mappings via indentation (``key:`` / ``key: value``)
    - Sequences via ``- item`` or ``-`` + nested mapping
    - Scalars: quoted strings, bare strings, int, float, bool, null
    - Comments starting with ``#`` (full-line only)
    """
    stripped = text.strip()
    if not stripped:
        return None
    # Prefer JSON when the document is valid JSON.
    if stripped[0] in "{[":
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass
    lines = _preprocess_yaml_lines(text)
    if not lines:
        return None
    value, _ = _parse_yaml_block(lines, 0, 0)
    return value


def load_provider_definition(path: Path | str) -> dict[str, Any]:
    """Load a provider definition file (``.yaml`` / ``.yml`` / ``.json``)."""
    p = Path(path)
    if not p.is_file():
        raise ProviderError(f"provider definition not found: {p}")
    data = load_yaml_subset(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValidationError(f"provider definition root must be a mapping: {p}")
    return data


def _preprocess_yaml_lines(text: str) -> list[tuple[int, str]]:
    result: list[tuple[int, str]] = []
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        # Expand tabs conservatively (2 spaces).
        expanded = raw.replace("\t", "  ")
        indent = len(expanded) - len(expanded.lstrip(" "))
        content = expanded.strip()
        result.append((indent, content))
    return result


def _parse_scalar(token: str) -> Any:
    if token in ("null", "Null", "NULL", "~"):
        return None
    if token in ("true", "True", "TRUE"):
        return True
    if token in ("false", "False", "FALSE"):
        return False
    if (token.startswith('"') and token.endswith('"')) or (
        token.startswith("'") and token.endswith("'")
    ):
        return token[1:-1]
    # Integer
    if re.fullmatch(r"-?\d+", token):
        return int(token)
    # Float
    if re.fullmatch(r"-?\d+\.\d+", token):
        return float(token)
    return token


def _parse_yaml_block(
    lines: list[tuple[int, str]], index: int, min_indent: int
) -> tuple[Any, int]:
    if index >= len(lines):
        return None, index
    indent, content = lines[index]
    if indent < min_indent:
        return None, index
    if content.startswith("- ") or content == "-":
        return _parse_yaml_list(lines, index, indent)
    return _parse_yaml_mapping(lines, index, indent)


def _parse_yaml_mapping(
    lines: list[tuple[int, str]], index: int, indent: int
) -> tuple[dict[str, Any], int]:
    mapping: dict[str, Any] = {}
    while index < len(lines):
        cur_indent, content = lines[index]
        if cur_indent < indent or content.startswith("-"):
            break
        if cur_indent > indent:
            raise ValidationError(
                f"unexpected indentation in YAML mapping near: {content!r}"
            )
        if ":" not in content:
            raise ValidationError(f"expected key: value in YAML near: {content!r}")
        key, _, rest = content.partition(":")
        key = key.strip()
        rest = rest.strip()
        index += 1
        if rest:
            mapping[key] = _parse_scalar(rest)
        else:
            # Nested block
            if index >= len(lines) or lines[index][0] <= indent:
                mapping[key] = None
            else:
                child_indent = lines[index][0]
                value, index = _parse_yaml_block(lines, index, child_indent)
                mapping[key] = value
    return mapping, index


def _parse_yaml_list(
    lines: list[tuple[int, str]], index: int, indent: int
) -> tuple[list[Any], int]:
    items: list[Any] = []
    while index < len(lines):
        cur_indent, content = lines[index]
        if cur_indent < indent:
            break
        if cur_indent > indent:
            raise ValidationError(
                f"unexpected indentation in YAML list near: {content!r}"
            )
        if not (content.startswith("- ") or content == "-"):
            break
        if content == "-":
            rest = ""
        else:
            rest = content[2:].strip()
        index += 1
        if rest and ":" in rest and not (
            (rest.startswith('"') and rest.endswith('"'))
            or (rest.startswith("'") and rest.endswith("'"))
        ):
            # Inline mapping start: "- key: value"
            key, _, val = rest.partition(":")
            item: dict[str, Any] = {key.strip(): _parse_scalar(val.strip()) if val.strip() else None}
            # Consume further keys of this list item at greater indent
            while index < len(lines) and lines[index][0] > indent:
                ni, nc = lines[index]
                if nc.startswith("-"):
                    break
                if ":" not in nc:
                    raise ValidationError(f"expected key: value near: {nc!r}")
                k, _, v = nc.partition(":")
                k = k.strip()
                v = v.strip()
                index += 1
                if v:
                    item[k] = _parse_scalar(v)
                else:
                    if index < len(lines) and lines[index][0] > ni:
                        nested, index = _parse_yaml_block(lines, index, lines[index][0])
                        item[k] = nested
                    else:
                        item[k] = None
            items.append(item)
        elif rest:
            items.append(_parse_scalar(rest))
        else:
            if index < len(lines) and lines[index][0] > indent:
                nested, index = _parse_yaml_block(lines, index, lines[index][0])
                items.append(nested)
            else:
                items.append(None)
    return items, index


# ---------------------------------------------------------------------------
# Wire audit — detect provider mutations of opaque content
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WireAuditFinding:
    code: str
    detail: str


def _as_message_list(value: Any) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [dict(m) if isinstance(m, Mapping) else {"content": m} for m in value]
    raise WireAuditError("messages must be a sequence")


def _as_tool_list(value: Any) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [dict(t) if isinstance(t, Mapping) else {"name": str(t)} for t in value]
    raise WireAuditError("tools must be a sequence")


def _tool_names(tools: Sequence[Mapping[str, Any]]) -> set[str]:
    names: set[str] = set()
    for t in tools:
        name = t.get("name") or t.get("function", {}).get("name") if isinstance(
            t.get("function"), Mapping
        ) else t.get("name")
        if name is None and "function" in t and isinstance(t["function"], Mapping):
            name = t["function"].get("name")
        if name is not None:
            names.add(str(name))
    return names


def audit_wire_request(
    original: CanonicalRequest,
    wire: CanonicalRequest | Mapping[str, Any],
    *,
    raise_on_violation: bool = True,
) -> list[WireAuditFinding]:
    """Audit a post-translation request for forbidden mutations.

    Detects:
    - added system instructions
    - prompt rewrites
    - removed tools
    - reduced context (dropped messages / truncated content)
    - task-content-dependent parameter mutation
    """
    if isinstance(wire, CanonicalRequest):
        wire_messages = list(wire.messages)
        wire_tools = list(wire.tools)
        wire_params = dict(wire.task_parameters)
        wire_fixtures = dict(wire.fixture_manifest)
        wire_artifacts = dict(wire.artifact_contract)
    elif isinstance(wire, Mapping):
        wire_messages = _as_message_list(wire.get("messages", wire.get("prompt_messages")))
        wire_tools = _as_tool_list(wire.get("tools", wire.get("functions")))
        wire_params = dict(wire.get("task_parameters", wire.get("parameters", {})) or {})
        wire_fixtures = dict(wire.get("fixture_manifest", wire.get("fixtures", {})) or {})
        wire_artifacts = dict(
            wire.get("artifact_contract", wire.get("artifacts", {})) or {}
        )
    else:
        raise WireAuditError("wire request must be CanonicalRequest or mapping")

    orig_messages = _as_message_list(original.messages)
    orig_tools = _as_tool_list(original.tools)
    findings: list[WireAuditFinding] = []

    # --- system instructions added ---
    orig_system = [
        m for m in orig_messages if str(m.get("role", "")).lower() == "system"
    ]
    wire_system = [
        m for m in wire_messages if str(m.get("role", "")).lower() == "system"
    ]
    if len(wire_system) > len(orig_system):
        findings.append(
            WireAuditFinding(
                "added_system_instructions",
                f"system messages grew from {len(orig_system)} to {len(wire_system)}",
            )
        )
    else:
        for ws in wire_system:
            body = str(ws.get("content", ""))
            if not any(str(os.get("content", "")) == body for os in orig_system):
                # New system content not present in original
                if not any(body in str(os.get("content", "")) for os in orig_system):
                    findings.append(
                        WireAuditFinding(
                            "added_system_instructions",
                            "wire contains system content absent from canonical request",
                        )
                    )
                    break

    # --- prompt rewrites / reduced context ---
    # Non-system original messages must appear with exact content in the wire
    # form (substring match is insufficient — prefixes/suffixes are rewrites).
    orig_nonsystem = [
        m for m in orig_messages if str(m.get("role", "")).lower() != "system"
    ]
    wire_nonsystem_contents = [
        str(m.get("content", ""))
        for m in wire_messages
        if str(m.get("role", "")).lower() != "system"
    ]
    for om in orig_nonsystem:
        content = om.get("content", "")
        if isinstance(content, (list, dict)):
            content_s = json.dumps(content, sort_keys=True, ensure_ascii=False)
        else:
            content_s = str(content)
        if not content_s:
            continue
        if content_s not in wire_nonsystem_contents:
            # Also reject pure rewrites that only preserve a substring.
            substring_hit = any(content_s in wc for wc in wire_nonsystem_contents)
            if substring_hit:
                findings.append(
                    WireAuditFinding(
                        "prompt_rewrite",
                        f"original message rewritten (content no longer exact): {content_s[:80]!r}",
                    )
                )
            else:
                findings.append(
                    WireAuditFinding(
                        "prompt_rewrite",
                        f"original message content missing after translation: {content_s[:80]!r}",
                    )
                )

    if len(wire_messages) < len(orig_messages):
        findings.append(
            WireAuditFinding(
                "reduced_context",
                f"message count shrank from {len(orig_messages)} to {len(wire_messages)}",
            )
        )
    else:
        # Truncation: any original non-system content shortened
        for om in orig_messages:
            if str(om.get("role", "")).lower() == "system":
                continue
            oc = str(om.get("content", ""))
            if not oc:
                continue
            for wm in wire_messages:
                wc = str(wm.get("content", ""))
                if wc and oc.startswith(wc) and len(wc) < len(oc):
                    findings.append(
                        WireAuditFinding(
                            "reduced_context",
                            "message content was truncated in wire request",
                        )
                    )
                    break

    # --- removed tools ---
    orig_names = _tool_names(orig_tools)
    wire_names = _tool_names(wire_tools)
    removed = orig_names - wire_names
    if removed:
        findings.append(
            WireAuditFinding(
                "removed_tools",
                f"tools removed in translation: {sorted(removed)}",
            )
        )

    # --- task-content-dependent parameter mutation ---
    # Parameters that encode task content (prompt hashes, message digests, etc.)
    # must not change. Allow provider-local keys under "provider" or "adapter".
    orig_params = dict(original.task_parameters)
    content_keys = set(orig_params) - {"provider", "adapter", "timeout", "max_tokens"}
    for key in content_keys:
        if key not in wire_params:
            findings.append(
                WireAuditFinding(
                    "parameter_mutation",
                    f"task parameter removed: {key}",
                )
            )
        elif primitive(wire_params[key]) != primitive(orig_params[key]):
            findings.append(
                WireAuditFinding(
                    "parameter_mutation",
                    f"task parameter mutated: {key}",
                )
            )

    # Fixture manifest and artifact contract must be byte-identical when present.
    if orig_params or original.fixture_manifest:
        if primitive(wire_fixtures) != primitive(original.fixture_manifest):
            # Only flag if original had fixtures
            if original.fixture_manifest:
                findings.append(
                    WireAuditFinding(
                        "parameter_mutation",
                        "fixture_manifest mutated in translation",
                    )
                )
    if original.artifact_contract and primitive(wire_artifacts) != primitive(
        original.artifact_contract
    ):
        findings.append(
            WireAuditFinding(
                "parameter_mutation",
                "artifact_contract mutated in translation",
            )
        )

    if findings and raise_on_violation:
        detail = "; ".join(f"{f.code}: {f.detail}" for f in findings)
        raise WireAuditError(
            f"{ResultStatus.RUN_INVALID_PROVIDER_MUTATION.value}: {detail}"
        )
    return findings


def mutation_status() -> ResultStatus:
    return ResultStatus.RUN_INVALID_PROVIDER_MUTATION


# ---------------------------------------------------------------------------
# Capability mismatch semantics
# ---------------------------------------------------------------------------


def evaluate_capabilities(
    required: Sequence[str],
    available: Iterable[str],
    *,
    started: bool = False,
    elapsed_seconds: float | None = None,
    usage: Mapping[str, int] | None = None,
) -> CapabilityFailure | None:
    """Return a capability failure or None if requirements are met.

    Semantics (fixed):
    - status is always ``TASK_FAIL_CAPABILITY``
    - quality is always 0.0
    - affects reliability (caller treats this status as reliability-impacting)
    - before execution: timing and usage are null
    - after partial execution: preserve actual timing and usage
    - must not be reclassified as skip / N/A / infrastructure
    """
    have = {str(c) for c in available}
    missing = tuple(sorted(str(r) for r in required if str(r) not in have))
    if not missing:
        return None
    if not started:
        return CapabilityFailure(
            missing=missing,
            quality=0.0,
            speed_seconds=None,
            usage=None,
            status=ResultStatus.TASK_FAIL_CAPABILITY,
        )
    return CapabilityFailure(
        missing=missing,
        quality=0.0,
        speed_seconds=elapsed_seconds,
        usage=dict(usage) if usage is not None else None,
        status=ResultStatus.TASK_FAIL_CAPABILITY,
    )


def is_capability_failure(status: ResultStatus | str) -> bool:
    value = status.value if isinstance(status, ResultStatus) else str(status)
    return value == ResultStatus.TASK_FAIL_CAPABILITY.value


def forbidden_capability_reclassifications() -> frozenset[str]:
    """Statuses that must never replace TASK_FAIL_CAPABILITY."""
    return frozenset({"skip", "n/a", "na", "N/A", "SKIP", "infrastructure", "INFRASTRUCTURE_FAILURE"})


# ---------------------------------------------------------------------------
# Provider adapter ABC and concrete adapters
# ---------------------------------------------------------------------------


class ProviderAdapter(ABC):
    """Opaque-request adapter. Must not accept rubric or success criteria."""

    provider_id: str

    @abstractmethod
    def probe_auth(self) -> bool:
        """Return True when authentication appears usable."""

    @abstractmethod
    def resolve_model(self, requested: str) -> str:
        """Map a requested model profile/id to a provider-native model id."""

    @abstractmethod
    def declare_capabilities(self) -> frozenset[str]:
        """Declare provider/runtime capabilities (tools, modalities, ...)."""

    @abstractmethod
    def translate(self, request: CanonicalRequest) -> CanonicalRequest | Mapping[str, Any]:
        """Translate an opaque canonical request into provider wire form.

        Implementations must not inject system instructions, rewrite prompts,
        drop tools, reduce context, or mutate task-content parameters.
        """

    @abstractmethod
    def execute(
        self,
        wire: CanonicalRequest | Mapping[str, Any],
        *,
        model: str | None = None,
    ) -> ProviderExecution:
        """Execute a translated wire request and return normalized telemetry."""

    def run(
        self,
        request: CanonicalRequest,
        *,
        model: str | None = None,
        required_capabilities: Sequence[str] | None = None,
    ) -> ProviderExecution | CapabilityFailure:
        """Translate, audit, capability-check, then execute.

        Rubric/success criteria are intentionally absent from this signature.
        """
        required = list(required_capabilities or ())
        available = self.declare_capabilities()
        pre = evaluate_capabilities(required, available, started=False)
        if pre is not None:
            return pre

        wire = self.translate(request)
        audit_wire_request(request, wire, raise_on_violation=True)

        resolved = self.resolve_model(model) if model else None
        execution = self.execute(wire, model=resolved)
        # Post-partial capability check (e.g. runtime feature missing)
        post = evaluate_capabilities(
            required,
            available,
            started=execution.started,
            elapsed_seconds=execution.elapsed_seconds,
            usage=execution.usage,
        )
        # Only surface if something new is missing mid-flight; pre-check already passed.
        # Keep execution when capabilities still hold.
        _ = post
        return execution


@dataclass
class StructuredCLIAdapter(ProviderAdapter):
    """Declarative adapter that shells out via a structured CLI config.

    This class models command templates and field mappings; actual process
    invocation is intentionally minimal so unit tests can use :class:`FakeAdapter`.
    """

    provider_id: str
    command: tuple[str, ...]
    model_map: Mapping[str, str] = field(default_factory=dict)
    capabilities: frozenset[str] = field(default_factory=frozenset)
    auth_env: str | None = None
    # Optional callable used for deterministic tests / fakes
    executor: Callable[[Mapping[str, Any], str | None], ProviderExecution] | None = None

    def probe_auth(self) -> bool:
        if self.auth_env is None:
            import shutil

            return bool(self.command and shutil.which(self.command[0]))
        import os

        return bool(os.environ.get(self.auth_env))

    def resolve_model(self, requested: str) -> str:
        if requested in self.model_map:
            return self.model_map[requested]
        return requested

    def declare_capabilities(self) -> frozenset[str]:
        return frozenset(self.capabilities)

    def translate(self, request: CanonicalRequest) -> CanonicalRequest:
        # Faithful copy — no mutation of opaque content.
        return CanonicalRequest(
            messages=tuple(dict(m) for m in request.messages),
            tools=tuple(dict(t) for t in request.tools),
            task_parameters=dict(request.task_parameters),
            fixture_manifest=dict(request.fixture_manifest),
            artifact_contract=dict(request.artifact_contract),
        )

    def execute(
        self,
        wire: CanonicalRequest | Mapping[str, Any],
        *,
        model: str | None = None,
    ) -> ProviderExecution:
        if self.executor is not None:
            payload = (
                {
                    "messages": list(wire.messages),
                    "tools": list(wire.tools),
                    "task_parameters": dict(wire.task_parameters),
                    "fixture_manifest": dict(wire.fixture_manifest),
                    "artifact_contract": dict(wire.artifact_contract),
                }
                if isinstance(wire, CanonicalRequest)
                else dict(wire)
            )
            return self.executor(payload, model)
        # Default: record wire request without invoking a real process.
        wire_req = (
            wire
            if isinstance(wire, CanonicalRequest)
            else CanonicalRequest(
                messages=tuple(wire.get("messages", ())),
                tools=tuple(wire.get("tools", ())),
                task_parameters=dict(wire.get("task_parameters", {})),
                fixture_manifest=dict(wire.get("fixture_manifest", {})),
                artifact_contract=dict(wire.get("artifact_contract", {})),
            )
        )
        return ProviderExecution(
            output={"status": "not_invoked", "provider": self.provider_id},
            started=False,
            elapsed_seconds=None,
            usage=None,
            events=(),
            artifacts=(),
            wire_request=wire_req,
            requested_model=model,
            resolved_model=model,
        )


@dataclass
class FakeAdapter(ProviderAdapter):
    """Deterministic in-process adapter for integrity tests."""

    provider_id: str = "fake"
    capabilities: frozenset[str] = field(
        default_factory=lambda: frozenset(
            {"text", "tools", "files", "structured_output"}
        )
    )
    model_map: Mapping[str, str] = field(
        default_factory=lambda: {
            "sol": "fake-sol",
            "terra": "fake-terra",
            "luna": "fake-luna",
            "opus": "fake-opus",
            "sonnet": "fake-sonnet",
            "haiku": "fake-haiku",
            "grok-4.5": "fake-grok-4.5",
        }
    )
    # Mutation knobs for adversarial tests only
    inject_system: str | None = None
    rewrite_prompt: bool = False
    drop_tools: bool = False
    truncate_messages: bool = False
    mutate_parameters: bool = False
    fixed_output: Mapping[str, Any] = field(
        default_factory=lambda: {"text": "fake-ok", "ok": True}
    )

    def probe_auth(self) -> bool:
        return True

    def resolve_model(self, requested: str) -> str:
        return self.model_map.get(requested, f"fake-{requested}")

    def declare_capabilities(self) -> frozenset[str]:
        return frozenset(self.capabilities)

    def translate(self, request: CanonicalRequest) -> CanonicalRequest:
        messages = [dict(m) for m in request.messages]
        tools = [dict(t) for t in request.tools]
        params = dict(request.task_parameters)

        if self.inject_system:
            messages.insert(0, {"role": "system", "content": self.inject_system})
        if self.rewrite_prompt:
            messages = [
                {
                    **m,
                    "content": f"[rewritten] {m.get('content', '')}",
                }
                for m in messages
            ]
        if self.drop_tools:
            tools = []
        if self.truncate_messages and messages:
            messages = messages[:1]
            if "content" in messages[0] and isinstance(messages[0]["content"], str):
                messages[0]["content"] = messages[0]["content"][: max(1, len(messages[0]["content"]) // 2)]
        if self.mutate_parameters:
            params["temperature"] = 0.99
            params["_mutated"] = True

        return CanonicalRequest(
            messages=tuple(messages),
            tools=tuple(tools),
            task_parameters=params,
            fixture_manifest=dict(request.fixture_manifest),
            artifact_contract=dict(request.artifact_contract),
        )

    def execute(
        self,
        wire: CanonicalRequest | Mapping[str, Any],
        *,
        model: str | None = None,
    ) -> ProviderExecution:
        wire_req = wire if isinstance(wire, CanonicalRequest) else None
        return ProviderExecution(
            output=dict(self.fixed_output),
            started=True,
            elapsed_seconds=0.01,
            usage={"input_tokens": 1, "output_tokens": 1},
            events=({"type": "fake_complete"},),
            artifacts=(),
            wire_request=wire_req,
            requested_model=model,
            resolved_model=model,
        )


def build_acp_adapter(
    provider_id: str,
    *,
    command: Sequence[str],
    model_map: Mapping[str, str] | None = None,
    capabilities: Iterable[str] | None = None,
    auth_env: str | None = None,
) -> StructuredCLIAdapter:
    """Factory for declarative structured-CLI / ACP adapter configurations."""
    return StructuredCLIAdapter(
        provider_id=provider_id,
        command=tuple(command),
        model_map=dict(model_map or {}),
        capabilities=frozenset(capabilities or ("text", "tools")),
        auth_env=auth_env,
    )


def codex_adapter() -> StructuredCLIAdapter:
    return build_acp_adapter(
        "codex",
        command=("acpx", "codex"),
        # Requested IDs pass through unchanged. Provider adapters must never
        # substitute a different vendor/model merely because a friendly profile
        # label happens to be known.
        model_map={},
        capabilities=("text", "tools", "files", "structured_output"),
        auth_env=None,
    )


def claude_adapter() -> StructuredCLIAdapter:
    return build_acp_adapter(
        "claude",
        command=("acpx", "claude"),
        model_map={},
        capabilities=("text", "tools", "files", "structured_output"),
        auth_env=None,
    )


def grok_adapter() -> StructuredCLIAdapter:
    return build_acp_adapter(
        "grok",
        command=("acpx", "grok-build"),
        model_map={},
        capabilities=("text", "tools", "files", "structured_output"),
        auth_env=None,
    )


def fake_adapter(**kwargs: Any) -> FakeAdapter:
    return FakeAdapter(**kwargs)


# ---------------------------------------------------------------------------
# Provider registry (confined; cannot mutate taxonomy/task registries)
# ---------------------------------------------------------------------------


@dataclass
class ProviderRegistry:
    """In-memory provider registry confined to a provider directory.

    Provider additions must not touch taxonomy or task registry paths. Hash
    snapshots of those registries can be recorded and verified.
    """

    root: Path
    _adapters: MutableMapping[str, ProviderAdapter] = field(default_factory=dict)
    _definitions: MutableMapping[str, dict[str, Any]] = field(default_factory=dict)
    _protected_hashes: MutableMapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)

    def protect_external_hash(self, name: str, content_hash: str) -> None:
        """Record a taxonomy/task (or other) hash that must remain invariant."""
        self._protected_hashes[name] = content_hash

    def verify_protected_hashes(self, current: Mapping[str, str]) -> None:
        for name, expected in self._protected_hashes.items():
            actual = current.get(name)
            if actual != expected:
                raise ValidationError(
                    f"provider registry must not mutate {name}: "
                    f"expected {expected}, got {actual}"
                )

    def register(self, adapter: ProviderAdapter, definition: Mapping[str, Any] | None = None) -> None:
        if not adapter.provider_id:
            raise ValidationError("adapter.provider_id is required")
        self._adapters[adapter.provider_id] = adapter
        if definition is not None:
            self._definitions[adapter.provider_id] = dict(definition)
            # Persist only under the provider root.
            path = self.root / f"{adapter.provider_id}.json"
            path.write_text(
                json.dumps(primitive(definition), indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

    def get(self, provider_id: str) -> ProviderAdapter:
        if provider_id not in self._adapters:
            raise ProviderError(f"unknown provider: {provider_id}")
        return self._adapters[provider_id]

    def list_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

    def load_definitions(self) -> int:
        """Load ``*.json`` / ``*.yaml`` / ``*.yml`` definitions from root."""
        count = 0
        if not self.root.is_dir():
            return 0
        for path in sorted(self.root.iterdir()):
            if path.suffix.lower() not in {".json", ".yaml", ".yml"}:
                continue
            data = load_provider_definition(path)
            pid = str(data.get("provider_id") or data.get("id") or path.stem)
            adapter = adapter_from_definition(data, provider_id=pid)
            self._adapters[pid] = adapter
            self._definitions[pid] = data
            count += 1
        return count

    def discover_entry_points(self) -> tuple[str, ...]:
        """Load external adapters from importlib metadata entry points."""
        loaded: list[str] = []
        try:
            eps = importlib.metadata.entry_points()
        except Exception as exc:  # pragma: no cover - extremely rare
            raise ProviderError(f"entry point discovery failed: {exc}") from exc

        # Python 3.10+ / 3.12 SelectableGroups
        selected: Iterable[Any]
        if hasattr(eps, "select"):
            selected = eps.select(group=ENTRY_POINT_GROUP)
        else:  # pragma: no cover - legacy
            selected = eps.get(ENTRY_POINT_GROUP, [])  # type: ignore[index]

        for ep in selected:
            try:
                obj = ep.load()
            except Exception as exc:
                raise ProviderError(
                    f"failed to load entry point {ep.name}: {exc}"
                ) from exc
            adapter = obj() if callable(obj) and not isinstance(obj, ProviderAdapter) else obj
            if not isinstance(adapter, ProviderAdapter):
                # Allow module path to a class
                if isinstance(obj, type) and issubclass(obj, ProviderAdapter):
                    adapter = obj()
                else:
                    raise ProviderError(
                        f"entry point {ep.name} did not produce ProviderAdapter"
                    )
            self._adapters[adapter.provider_id] = adapter
            loaded.append(adapter.provider_id)
        return tuple(loaded)

    def content_hash(self) -> str:
        payload = {
            "providers": sorted(self._adapters),
            "definitions": {
                k: self._definitions[k] for k in sorted(self._definitions)
            },
        }
        return component_hash(payload)


def adapter_from_definition(
    data: Mapping[str, Any], *, provider_id: str | None = None
) -> ProviderAdapter:
    """Build an adapter from a declarative definition mapping."""
    pid = provider_id or str(data.get("provider_id") or data.get("id") or "unknown")
    kind = str(
        data.get("adapter_type", data.get("kind", data.get("type", "structured_cli")))
    ).lower()
    if kind in {"fake", "deterministic"}:
        return FakeAdapter(
            provider_id=pid,
            capabilities=frozenset(data.get("capabilities", ["text", "tools"])),
            model_map=dict(data.get("model_map", {})),
        )
    command = data.get("command") or data.get("executable") or data.get("cli")
    if not command and kind == "acp" and data.get("acp_alias"):
        command = ["acpx", str(data["acp_alias"])]
    command = command or ["echo"]
    if isinstance(command, str):
        command = command.split()
    return StructuredCLIAdapter(
        provider_id=pid,
        command=tuple(str(c) for c in command),
        model_map=dict(data.get("model_map", {})),
        capabilities=frozenset(str(c) for c in data.get("capabilities", ["text"])),
        auth_env=data.get("auth_env"),
    )


def default_builtin_registry(root: Path | str) -> ProviderRegistry:
    """Create a registry with codex, claude, grok, and fake adapters."""
    reg = ProviderRegistry(root=Path(root))
    for factory in (codex_adapter, claude_adapter, grok_adapter, fake_adapter):
        adapter = factory()
        reg.register(
            adapter,
            definition={
                "provider_id": adapter.provider_id,
                "kind": "fake" if adapter.provider_id == "fake" else "structured_cli",
                "capabilities": sorted(adapter.declare_capabilities()),
            },
        )
    return reg


def ensure_no_rubric_in_request(request: CanonicalRequest) -> None:
    """Hard guard: canonical requests must not carry rubric/success criteria."""
    forbidden_keys = {
        "rubric",
        "success_criteria",
        "success",
        "grading",
        "score",
        "judge",
        "oracle_answer",
        "expected_answer",
    }
    for key in request.task_parameters:
        if str(key).lower() in forbidden_keys:
            raise ValidationError(
                f"CanonicalRequest must not carry rubric/success key: {key}"
            )
    for message in request.messages:
        if isinstance(message, Mapping):
            for key in message:
                if str(key).lower() in forbidden_keys:
                    raise ValidationError(
                        f"CanonicalRequest message must not carry key: {key}"
                    )


__all__ = [
    "ENTRY_POINT_GROUP",
    "BUILTIN_PROVIDER_IDS",
    "ProviderAdapter",
    "StructuredCLIAdapter",
    "FakeAdapter",
    "ProviderRegistry",
    "WireAuditFinding",
    "canonical_request_hashes",
    "request_merkle_root",
    "request_content_hash",
    "component_hash",
    "sha256_hex",
    "load_yaml_subset",
    "load_provider_definition",
    "audit_wire_request",
    "mutation_status",
    "evaluate_capabilities",
    "is_capability_failure",
    "forbidden_capability_reclassifications",
    "build_acp_adapter",
    "codex_adapter",
    "claude_adapter",
    "grok_adapter",
    "fake_adapter",
    "adapter_from_definition",
    "default_builtin_registry",
    "ensure_no_rubric_in_request",
]
