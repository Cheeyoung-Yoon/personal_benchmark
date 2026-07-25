"""Independent provider and model registries with mutation-boundary checks."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .canonical import atomic_write_json, content_hash, tree_hash
from .errors import ValidationError


@dataclass(frozen=True)
class ProviderRecord:
    provider_id: str
    adapter_type: str
    acp_alias: str | None = None
    executable: tuple[str, ...] = ()
    auth_probe: tuple[str, ...] = ()
    event_parser: str = "acp"
    permission_mapping: Mapping[str, str] = field(default_factory=dict)
    capabilities: frozenset[str] = field(default_factory=frozenset)
    plugin: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ProviderRecord":
        provider_id = str(data.get("provider_id", data.get("id", ""))).strip().lower()
        adapter_type = str(
            data.get("adapter_type", data.get("kind", data.get("type", "")))
        ).strip()
        if not provider_id or not adapter_type:
            raise ValidationError("provider requires provider_id and adapter_type/kind")
        if not provider_id or not provider_id.replace("-", "").replace("_", "").isalnum():
            raise ValidationError("provider_id must contain only letters, digits, '-' or '_'")
        return cls(
            provider_id=provider_id,
            adapter_type=adapter_type,
            acp_alias=str(data["acp_alias"]) if data.get("acp_alias") else None,
            executable=tuple(
                str(v)
                for v in data.get(
                    "executable",
                    data.get("command", ()) if not isinstance(data.get("command"), str) else str(data["command"]).split(),
                )
            ),
            auth_probe=tuple(str(v) for v in data.get("auth_probe", ())),
            event_parser=str(data.get("event_parser", "acp")),
            permission_mapping={str(k): str(v) for k, v in data.get("permission_mapping", {}).items()},
            capabilities=frozenset(str(v) for v in data.get("capabilities", ())),
            plugin=str(data["plugin"]) if data.get("plugin") else None,
        )


@dataclass(frozen=True)
class ModelProfile:
    profile_id: str
    provider_id: str
    requested_model_id: str
    resolved_model_id: str | None = None
    provider_default_effort: str | None = None
    context_metadata: Mapping[str, Any] = field(default_factory=dict)
    candidate_eligible: bool = True
    judge_eligible: bool = False
    rubric_author_eligible: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ModelProfile":
        for key in ("profile_id", "provider_id", "requested_model_id"):
            if not str(data.get(key, "")).strip():
                raise ValidationError(f"model profile requires {key}")
        return cls(
            profile_id=str(data["profile_id"]),
            provider_id=str(data["provider_id"]),
            requested_model_id=str(data["requested_model_id"]),
            resolved_model_id=(str(data["resolved_model_id"]) if data.get("resolved_model_id") else None),
            provider_default_effort=(
                str(data["provider_default_effort"])
                if data.get("provider_default_effort") is not None
                else None
            ),
            context_metadata=dict(data.get("context_metadata", {})),
            candidate_eligible=bool(data.get("candidate_eligible", True)),
            judge_eligible=bool(data.get("judge_eligible", False)),
            rubric_author_eligible=bool(data.get("rubric_author_eligible", False)),
        )


class JsonDirectoryRegistry:
    def __init__(self, directory: Path):
        self.directory = directory

    def _path(self, item_id: str) -> Path:
        return self.directory / f"{item_id}.json"

    def add(self, item_id: str, value: Mapping[str, Any], *, replace: bool = False) -> Path:
        path = self._path(item_id)
        if path.exists() and not replace:
            raise ValidationError(f"registry item already exists: {item_id}")
        atomic_write_json(path, value)
        return path

    def get(self, item_id: str) -> dict[str, Any]:
        path = self._path(item_id)
        if not path.exists():
            raise ValidationError(f"unknown registry item: {item_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def list(self) -> list[dict[str, Any]]:
        if not self.directory.exists():
            return []
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.directory.glob("*.json"))]

    @property
    def hash(self) -> str:
        return tree_hash(self.directory)


class ProjectRegistries:
    """Four independent registries rooted below a project data directory."""

    def __init__(self, root: Path):
        self.root = root
        self.taxonomy = JsonDirectoryRegistry(root / "taxonomy")
        self.tasks = JsonDirectoryRegistry(root / "tasks")
        self.providers = JsonDirectoryRegistry(root / "providers")
        self.models = JsonDirectoryRegistry(root / "models")

    def invariant_hashes(self) -> tuple[str, str]:
        return self.taxonomy.hash, self.tasks.hash

    def add_provider(self, record: ProviderRecord) -> Path:
        before = self.invariant_hashes()
        path = self.providers.add(record.provider_id, _provider_payload(record))
        if self.invariant_hashes() != before:
            raise AssertionError("provider registration mutated taxonomy or task registry")
        return path

    def add_model(self, profile: ModelProfile) -> Path:
        self.resolve_provider(profile.provider_id)
        before = self.invariant_hashes()
        path = self.models.add(profile.profile_id, asdict(profile))
        if self.invariant_hashes() != before:
            raise AssertionError("model registration mutated taxonomy or task registry")
        return path

    def resolve_provider(self, provider_id: str) -> ProviderRecord:
        return ProviderRecord.from_dict(self.providers.get(provider_id))

    def resolve_model(self, profile_id: str) -> ModelProfile:
        return ModelProfile.from_dict(self.models.get(profile_id))

    def capability_matrix(self) -> list[dict[str, Any]]:
        providers = {p["provider_id"]: ProviderRecord.from_dict(p) for p in self.providers.list()}
        rows = []
        for data in self.models.list():
            model = ModelProfile.from_dict(data)
            provider = providers.get(model.provider_id)
            rows.append(
                {
                    "profile_id": model.profile_id,
                    "provider_id": model.provider_id,
                    "requested_model_id": model.requested_model_id,
                    "resolved_model_id": model.resolved_model_id,
                    "capabilities": sorted(provider.capabilities) if provider else [],
                }
            )
        return rows


def _provider_payload(record: ProviderRecord) -> dict[str, Any]:
    payload = asdict(record)
    payload["capabilities"] = sorted(record.capabilities)
    return payload


def registry_snapshot(registry: JsonDirectoryRegistry) -> dict[str, Any]:
    items = registry.list()
    return {"hash": content_hash(items), "items": items}
