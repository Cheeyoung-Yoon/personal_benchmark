"""Command-line interface for design and non-scored smoke operations."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

from .bootstrap import initialize_project
from .campaign import CampaignPlan, estimate_campaign
from .canonical import atomic_write_json
from .core import Phase
from .errors import BenchmarkError, PhaseError, ValidationError
from .readiness import build_readiness
from .registries import ModelProfile, ProjectRegistries, ProviderRecord
from .storage import BenchmarkStore, open_store


def _json_file(path: str | Path) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"cannot read JSON from {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValidationError("input must be a JSON object")
    return value


def _emit(value: Any) -> None:
    print(json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, default=str))


def _project(args: argparse.Namespace) -> Path:
    return Path(args.project).resolve()


def _registries(args: argparse.Namespace) -> ProjectRegistries:
    return initialize_project(_project(args))


def _store(args: argparse.Namespace) -> BenchmarkStore:
    initialize_project(_project(args))
    return open_store(
        _project(args) / "state.sqlite", os.environ.get("PBENCH_DATABASE_URL")
    )


def cmd_init(args: argparse.Namespace) -> dict[str, Any]:
    registries = initialize_project(_project(args))
    return {
        "project": str(_project(args)),
        "providers": len(registries.providers.list()),
        "models": len(registries.models.list()),
        "phase": "DESIGN",
    }


def cmd_provider(args: argparse.Namespace) -> Any:
    registries = _registries(args)
    if args.provider_command == "list":
        return registries.providers.list()
    if args.provider_command in {"add", "validate"}:
        from .providers import load_provider_definition

        data = load_provider_definition(args.file)
        record = ProviderRecord.from_dict(data)
        if args.provider_command == "validate":
            return {"valid": True, "provider_id": record.provider_id}
        path = registries.add_provider(record)
        return {"added": record.provider_id, "path": str(path)}
    if args.provider_command == "doctor":
        provider = registries.resolve_provider(args.provider_id)
        # A doctor probe is deliberately non-mutating and never runs a task.
        from .providers import adapter_from_definition

        adapter = adapter_from_definition(asdict(provider))
        result = adapter.probe_auth()
        return {"provider_id": provider.provider_id, "authentication": result}
    raise AssertionError(args.provider_command)


def cmd_model(args: argparse.Namespace) -> Any:
    registries = _registries(args)
    if args.model_command == "list":
        return registries.models.list()
    if args.model_command == "add":
        profile = ModelProfile.from_dict(_json_file(args.file))
        path = registries.add_model(profile)
        return {"added": profile.profile_id, "path": str(path)}
    if args.model_command == "resolve":
        profile = registries.resolve_model(args.profile_id)
        provider = registries.resolve_provider(profile.provider_id)
        from .providers import adapter_from_definition

        adapter = adapter_from_definition(asdict(provider))
        resolved = adapter.resolve_model(profile.requested_model_id)
        return {
            "profile_id": profile.profile_id,
            "provider_id": profile.provider_id,
            "requested_model_id": profile.requested_model_id,
            "resolved_model_id": resolved,
            "provider_default_effort": profile.provider_default_effort,
        }
    raise AssertionError(args.model_command)


def cmd_capability(args: argparse.Namespace) -> Any:
    return _registries(args).capability_matrix()


def cmd_task(args: argparse.Namespace) -> Any:
    from .tasks import task_from_mapping

    task = task_from_mapping(_json_file(args.file))
    if args.task_command == "validate":
        if not task.canonical_messages:
            raise ValidationError("task requires canonical_messages")
        if any(not variant.messages for variant in (task.solid, task.unsolid, task.shaky)):
            raise ValidationError("task requires solid, unsolid, and shaky messages")
        return {"valid": True, "task_id": task.task_id}
    if args.task_command == "hash":
        return {"task_id": task.task_id, "hashes": task.component_hashes(), "merkle_root": task.merkle_root()}
    raise AssertionError(args.task_command)


def cmd_campaign(args: argparse.Namespace) -> Any:
    data = _json_file(args.file)
    plan = CampaignPlan(
        campaign_id=str(data["campaign_id"]),
        phase=Phase(str(data.get("phase", "BENCHMARK"))),
        task_ids=tuple(data["task_ids"]),
        model_profile_ids=tuple(data["model_profile_ids"]),
        variants=tuple(data.get("variants", ("solid", "unsolid", "shaky"))),
        repetitions=int(data.get("repetitions", 3)),
    )
    if args.campaign_command == "plan":
        with _store(args) as store:
            store.add_campaign_plan(plan.campaign_id, plan.phase, plan.to_dict())
        return plan.to_dict()
    rates = _json_file(args.rates) if args.rates else {}
    return estimate_campaign(plan, rates)


def cmd_taxonomy(args: argparse.Namespace) -> Any:
    from .taxonomy import council_cli

    with _store(args) as store:
        return council_cli(args.taxonomy_command, args, store, _project(args), Path.cwd())


def cmd_smoke(args: argparse.Namespace) -> Any:
    from .smoke import run_smoke_campaign

    with _store(args) as store:
        return run_smoke_campaign(
            project_root=_project(args),
            store=store,
            campaign_id=args.campaign_id,
            profile_ids=tuple(args.profile or ()),
            fake=args.fake,
            explicit_new_campaign=args.new_campaign,
        )


def cmd_readiness(args: argparse.Namespace) -> Any:
    report = build_readiness(_project(args), Path.cwd())
    if args.output:
        atomic_write_json(Path(args.output), report)
    return report


def cmd_future(args: argparse.Namespace) -> Any:
    raise PhaseError(f"'{args.command}' is disabled: this release permits only DESIGN and SMOKE")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pbench", description=__doc__)
    parser.add_argument("--project", default=".pbench", help="benchmark state directory")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="initialize registries and SQLite state")
    init.set_defaults(handler=cmd_init)

    taxonomy = sub.add_parser("taxonomy")
    tax_sub = taxonomy.add_subparsers(dest="taxonomy_command", required=True)
    for name in ("propose", "review", "merge", "audit", "freeze"):
        item = tax_sub.add_parser(name)
        item.add_argument("--file")
        item.add_argument("--agent", choices=("codex", "claude", "grok"))
        item.add_argument("--output")
    taxonomy.set_defaults(handler=cmd_taxonomy)

    provider = sub.add_parser("provider")
    provider_sub = provider.add_subparsers(dest="provider_command", required=True)
    for name in ("add", "validate"):
        item = provider_sub.add_parser(name)
        item.add_argument("file")
    provider_sub.add_parser("list")
    doctor = provider_sub.add_parser("doctor")
    doctor.add_argument("provider_id")
    provider.set_defaults(handler=cmd_provider)

    model = sub.add_parser("model")
    model_sub = model.add_subparsers(dest="model_command", required=True)
    add_model = model_sub.add_parser("add")
    add_model.add_argument("file")
    model_sub.add_parser("list")
    resolve = model_sub.add_parser("resolve")
    resolve.add_argument("profile_id")
    model.set_defaults(handler=cmd_model)

    capability = sub.add_parser("capability")
    capability.add_subparsers(dest="capability_command", required=True).add_parser("matrix")
    capability.set_defaults(handler=cmd_capability)

    task = sub.add_parser("task")
    task_sub = task.add_subparsers(dest="task_command", required=True)
    for name in ("validate", "hash"):
        item = task_sub.add_parser(name)
        item.add_argument("file")
    task.set_defaults(handler=cmd_task)

    campaign = sub.add_parser("campaign")
    campaign_sub = campaign.add_subparsers(dest="campaign_command", required=True)
    plan = campaign_sub.add_parser("plan")
    plan.add_argument("file")
    estimate = campaign_sub.add_parser("estimate")
    estimate.add_argument("file")
    estimate.add_argument("--rates")
    campaign.set_defaults(handler=cmd_campaign)

    smoke = sub.add_parser("smoke")
    smoke.add_argument("--campaign-id", default="initial-seven")
    smoke.add_argument("--profile", action="append")
    smoke.add_argument("--fake", action="store_true", help="use deterministic fake provider")
    smoke.add_argument("--new-campaign", action="store_true", help="explicitly authorize a distinct smoke campaign")
    smoke.set_defaults(handler=cmd_smoke)

    readiness = sub.add_parser("readiness")
    readiness.add_argument("--output")
    readiness.set_defaults(handler=cmd_readiness)

    for name in ("rubric", "run", "judge", "audit", "pilot", "leaderboard"):
        future = sub.add_parser(name)
        future.set_defaults(handler=cmd_future)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.handler(args)
        if result is not None:
            _emit(result)
        return 0
    except BenchmarkError as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
