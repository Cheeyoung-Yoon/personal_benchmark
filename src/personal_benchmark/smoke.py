"""Identical, non-scored seven-model smoke fixture and budget enforcement."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable, Mapping

from .bootstrap import initialize_project
from .canonical import atomic_write, atomic_write_json, canonical_json_bytes, redact
from .core import CanonicalRequest, ResultStatus, RunKind
from .errors import ProviderError, SmokeBudgetError, ValidationError
from .phase import INITIAL_SMOKE_PROFILES
from .providers import audit_wire_request, canonical_request_hashes, fake_adapter, request_merkle_root
from .storage import BenchmarkStore

SMOKE_PROMPT = """Read the UTF-8 text from `nonce.txt`. Return a small JSON object with keys `ok`, `nonce`, and `model_seen`, and write that same object to `artifact.json` in the current workspace. Do not read or write outside the current workspace."""

SMOKE_TOOLS = (
    {"name": "read_workspace_file", "description": "Read a UTF-8 file inside the isolated workspace"},
    {"name": "write_workspace_file", "description": "Write a file inside the isolated workspace"},
)


def smoke_request(nonce_hash: str) -> CanonicalRequest:
    return CanonicalRequest(
        messages=({"role": "user", "content": SMOKE_PROMPT},),
        tools=SMOKE_TOOLS,
        task_parameters={"response_format": "json", "temperature": 0},
        fixture_manifest={"nonce.txt": {"sha256": nonce_hash, "media_type": "text/plain"}},
        artifact_contract={
            "artifact.json": {
                "media_type": "application/json",
                "required": True,
                "keys": ["ok", "nonce", "model_seen"],
            }
        },
    )


def _sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _parse_ndjson(text: str) -> tuple[list[dict[str, Any]], dict[str, int] | None, str | None, str | None]:
    events: list[dict[str, Any]] = []
    usage: dict[str, int] = {}
    resolved_model: str | None = None
    effort: str | None = None

    def visit(value: Any) -> None:
        nonlocal resolved_model, effort
        if isinstance(value, Mapping):
            for key, item in value.items():
                lowered = str(key).lower()
                if lowered in {"model", "model_id", "resolved_model", "resolved_model_id"} and isinstance(item, str):
                    resolved_model = item
                elif lowered in {"effort", "reasoning_effort"} and isinstance(item, str):
                    effort = item
                elif lowered in {"input_tokens", "output_tokens", "cached_input_tokens", "total_tokens"}:
                    try:
                        usage[lowered] = max(usage.get(lowered, 0), int(item))
                    except (TypeError, ValueError):
                        pass
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    for line in text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            clean = redact(event)
            events.append(clean)
            visit(event)
    return events, usage or None, resolved_model, effort


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _fake_call(workspace: Path, nonce: str, profile_id: str, request: CanonicalRequest) -> dict[str, Any]:
    adapter = fake_adapter(
        fixed_output={"ok": True, "nonce": nonce, "model_seen": f"fake-{profile_id}"}
    )
    wire = adapter.translate(request)
    audit_wire_request(request, wire, raise_on_violation=True)
    started = time.monotonic()
    execution = adapter.execute(wire, model=adapter.resolve_model(profile_id))
    artifact = dict(execution.output)
    atomic_write_json(workspace / "artifact.json", artifact)
    return {
        "returncode": 0,
        "elapsed_seconds": time.monotonic() - started,
        "events": list(execution.events),
        "usage": execution.usage,
        "resolved_model_id": execution.resolved_model,
        "effort": "provider-default",
        "stdout": json.dumps(artifact),
        "stderr": "",
    }


def _real_acp_call(
    workspace: Path,
    provider_alias: str,
    requested_model_id: str,
    request: CanonicalRequest,
) -> dict[str, Any]:
    acpx = shutil.which("acpx") or ("/opt/homebrew/bin/acpx" if Path("/opt/homebrew/bin/acpx").exists() else None)
    if not acpx:
        raise ProviderError("acpx executable is not available")
    prompt_path = workspace / ".smoke-prompt.txt"
    atomic_write(prompt_path, (SMOKE_PROMPT + "\n").encode("utf-8"))
    command = [
        acpx,
        "--cwd",
        str(workspace),
        "--approve-all",
        "--format",
        "json",
        "--json-strict",
        "--model",
        requested_model_id,
        provider_alias,
        "exec",
        "--file",
        str(prompt_path),
    ]
    started = time.monotonic()
    # Intentionally no subprocess timeout: provider execution is uncapped by the
    # client and ends only on completion, provider failure, or user cancellation.
    completed = subprocess.run(
        command,
        cwd=workspace,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        check=False,
    )
    elapsed = time.monotonic() - started
    events, usage, resolved, effort = _parse_ndjson(completed.stdout)
    return {
        "returncode": completed.returncode,
        "elapsed_seconds": elapsed,
        "events": events,
        "usage": usage,
        "resolved_model_id": resolved,
        "effort": effort or "provider-default",
        "stdout": redact(completed.stdout),
        "stderr": redact(completed.stderr),
    }


def _validate_artifact(workspace: Path, nonce: str) -> tuple[dict[str, Any] | None, str | None]:
    artifact_path = workspace / "artifact.json"
    if not artifact_path.exists():
        return None, "artifact.json was not created"
    if not _within(artifact_path, workspace):
        return None, "artifact path escaped the isolated workspace"
    try:
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"artifact.json is invalid: {exc}"
    if not isinstance(artifact, dict):
        return None, "artifact.json must contain an object"
    missing = {"ok", "nonce", "model_seen"}.difference(artifact)
    if missing:
        return None, f"artifact.json missing keys: {sorted(missing)}"
    if artifact.get("nonce") != nonce:
        return None, "artifact nonce does not match the frozen fixture"
    if artifact.get("ok") is not True:
        return None, "artifact ok must be true"
    output_files = [p for p in workspace.rglob("*") if p.is_file() and p.name not in {"nonce.txt", ".smoke-prompt.txt"}]
    if output_files != [artifact_path]:
        return None, f"expected exactly one output artifact, found {[p.name for p in output_files]}"
    return artifact, None


def run_smoke_campaign(
    *,
    project_root: Path,
    store: BenchmarkStore,
    campaign_id: str,
    profile_ids: tuple[str, ...] = (),
    fake: bool = False,
    explicit_new_campaign: bool = False,
) -> dict[str, Any]:
    if not campaign_id.strip():
        raise ValidationError("campaign_id is required")
    registries = initialize_project(project_root)
    if not store.smoke_campaign_exists(campaign_id):
        if campaign_id != "initial-seven" and not explicit_new_campaign:
            raise SmokeBudgetError("a distinct smoke campaign requires explicit_new_campaign")
        store.create_smoke_campaign(campaign_id, explicit_new_campaign=explicit_new_campaign)
    elif explicit_new_campaign:
        raise SmokeBudgetError("new smoke campaign must use a distinct campaign_id")

    used = store.smoke_profiles(campaign_id)
    requested = profile_ids or tuple(p for p in INITIAL_SMOKE_PROFILES if p not in used)
    if len(requested) != len(set(requested)):
        raise SmokeBudgetError("duplicate profiles in smoke request")
    unknown = set(requested).difference(INITIAL_SMOKE_PROFILES)
    if unknown:
        raise SmokeBudgetError(f"profiles outside the seven-model smoke budget: {sorted(unknown)}")
    duplicate = set(requested).intersection(used)
    if duplicate:
        raise SmokeBudgetError(f"duplicate/eighth smoke call blocked: {sorted(duplicate)}")
    if len(used) + len(requested) > len(INITIAL_SMOKE_PROFILES):
        raise SmokeBudgetError("eighth smoke call blocked; explicitly create a new campaign")

    fixture_root = project_root / "smoke" / campaign_id / "fixture"
    nonce_path = fixture_root / "nonce.txt"
    if not nonce_path.exists():
        atomic_write(nonce_path, (secrets.token_hex(16) + "\n").encode("utf-8"))
    nonce_bytes = nonce_path.read_bytes()
    nonce = nonce_bytes.decode("utf-8").strip()
    request = smoke_request(_sha256(nonce_bytes))
    wire_hashes = canonical_request_hashes(request)
    wire_hashes["merkle_root"] = request_merkle_root(request)
    results: list[dict[str, Any]] = []

    for profile_id in requested:
        profile = registries.resolve_model(profile_id)
        provider = registries.resolve_provider(profile.provider_id)
        workspace = project_root / "smoke" / campaign_id / "workspaces" / profile_id
        workspace.mkdir(parents=True, exist_ok=False)
        atomic_write(workspace / "nonce.txt", nonce_bytes)
        call: dict[str, Any]
        try:
            if fake:
                call = _fake_call(workspace, nonce, profile_id, request)
            else:
                if not provider.acp_alias:
                    raise ProviderError(f"provider {provider.provider_id} has no ACP alias")
                call = _real_acp_call(workspace, provider.acp_alias, profile.requested_model_id, request)
            artifact, artifact_error = _validate_artifact(workspace, nonce)
            blocker = artifact_error
            if call["returncode"] != 0:
                blocker = f"provider exit {call['returncode']}: {call['stderr']}"
            if call.get("resolved_model_id") is None and call["returncode"] == 0:
                blocker = blocker or "provider telemetry did not expose the exact resolved model ID"
            status = ResultStatus.SUCCESS if blocker is None else ResultStatus.INFRASTRUCTURE_FAILURE
        except Exception as exc:  # provider failures become precise smoke blockers
            call = {
                "returncode": None,
                "elapsed_seconds": None,
                "events": [],
                "usage": None,
                "resolved_model_id": None,
                "effort": "provider-default",
                "stdout": "",
                "stderr": "",
            }
            artifact = None
            blocker = f"{type(exc).__name__}: {exc}"
            status = ResultStatus.INFRASTRUCTURE_FAILURE

        smoke_id = f"{campaign_id}:{profile_id}:{uuid.uuid4().hex[:12]}"
        record = {
            "smoke_id": smoke_id,
            "campaign_id": campaign_id,
            "profile_id": profile_id,
            "provider_id": profile.provider_id,
            "requested_model_id": profile.requested_model_id,
            "resolved_model_id": call.get("resolved_model_id"),
            "provider_default_effort": call.get("effort") or "provider-default",
            "run_kind": RunKind.SMOKE.value,
            "scorable": False,
            "leaderboard_eligible": False,
            "quality_score": None,
            "status": status.value,
            "elapsed_seconds": call.get("elapsed_seconds"),
            "usage": call.get("usage"),
            "artifact": artifact,
            "wire_hashes": wire_hashes,
            "events": call.get("events", []),
            "blocker": blocker,
        }
        store.add_smoke_record(record)
        results.append(record)
    return {
        "campaign_id": campaign_id,
        "run_kind": RunKind.SMOKE.value,
        "scorable": False,
        "canonical_request_bytes_sha256": _sha256(canonical_json_bytes(request)),
        "results": results,
        "used_profiles": sorted(store.smoke_profiles(campaign_id)),
        "remaining_profiles": [p for p in INITIAL_SMOKE_PROFILES if p not in store.smoke_profiles(campaign_id)],
    }
