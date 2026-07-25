"""Create an empty project data layout and initial provider/model definitions."""

from __future__ import annotations

from pathlib import Path
import os

from .canonical import atomic_write_json
from .registries import ModelProfile, ProjectRegistries, ProviderRecord
from .storage import BenchmarkStore


INITIAL_PROVIDERS = (
    ProviderRecord(
        provider_id="codex",
        adapter_type="acp",
        acp_alias="codex",
        capabilities=frozenset({"filesystem_read", "filesystem_write", "terminal", "structured_output"}),
    ),
    ProviderRecord(
        provider_id="claude",
        adapter_type="acp",
        acp_alias="claude",
        capabilities=frozenset({"filesystem_read", "filesystem_write", "terminal", "structured_output"}),
    ),
    ProviderRecord(
        provider_id="grok",
        adapter_type="acp",
        acp_alias="grok-build",
        capabilities=frozenset({"filesystem_read", "filesystem_write", "terminal", "structured_output"}),
    ),
)


INITIAL_MODELS = (
    ModelProfile("sol", "codex", "gpt-5.6-sol"),
    ModelProfile("terra", "codex", "gpt-5.6-terra"),
    ModelProfile("luna", "codex", "gpt-5.6-luna"),
    ModelProfile("opus", "claude", "opus"),
    ModelProfile("sonnet", "claude", "sonnet"),
    ModelProfile("haiku", "claude", "haiku"),
    ModelProfile("grok-4.5", "grok", "grok-4.5"),
)


def initialize_project(root: Path) -> ProjectRegistries:
    root.mkdir(parents=True, exist_ok=True)
    registries = ProjectRegistries(root / "registries")
    for provider in INITIAL_PROVIDERS:
        if not (registries.providers.directory / f"{provider.provider_id}.json").exists():
            registries.add_provider(provider)
    for model in INITIAL_MODELS:
        if not (registries.models.directory / f"{model.profile_id}.json").exists():
            registries.add_model(model)
    phase_path = root / "phase.json"
    if not phase_path.exists():
        atomic_write_json(phase_path, {"phase": "DESIGN", "release_max_phase": "SMOKE"})
    if not os.environ.get("PBENCH_DATABASE_URL"):
        with BenchmarkStore(root / "state.sqlite"):
            pass
    return registries
