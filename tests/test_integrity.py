"""Adversarial integrity tests: provider boundary, wire audit, tasks, freeze."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from personal_benchmark.core import (
    CanonicalRequest,
    CapabilityFailure,
    ResultStatus,
)
from personal_benchmark.errors import (
    FreezeError,
    ValidationError,
    WireAuditError,
)
from personal_benchmark.providers import (
    FakeAdapter,
    ProviderRegistry,
    audit_wire_request,
    canonical_request_hashes,
    claude_adapter,
    codex_adapter,
    default_builtin_registry,
    ensure_no_rubric_in_request,
    evaluate_capabilities,
    fake_adapter,
    forbidden_capability_reclassifications,
    grok_adapter,
    is_capability_failure,
    load_yaml_subset,
    mutation_status,
    request_content_hash,
    request_merkle_root,
)
from personal_benchmark.tasks import (
    TaskRegistry,
    make_example_task,
    task_from_mapping,
)


def _sample_request() -> CanonicalRequest:
    return CanonicalRequest(
        messages=(
            {"role": "user", "content": "Echo the token: BENCHMARK-OK"},
            {"role": "user", "content": "Second turn for context."},
        ),
        tools=(
            {"name": "read_file", "description": "Read a file"},
            {"name": "write_file", "description": "Write a file"},
        ),
        task_parameters={"temperature": 0, "max_output": 256},
        fixture_manifest={"token": {"content_hash": "abc", "media_type": "text/plain"}},
        artifact_contract={"response": {"media_type": "text/plain", "required": True}},
    )


class TestCanonicalHashing(unittest.TestCase):
    def test_component_hashes_stable(self) -> None:
        req = _sample_request()
        h1 = canonical_request_hashes(req)
        h2 = canonical_request_hashes(req)
        self.assertEqual(h1, h2)
        for key in (
            "messages",
            "tools",
            "task_parameters",
            "fixture_manifest",
            "artifact_contract",
        ):
            self.assertIn(key, h1)
            self.assertEqual(len(h1[key]), 64)

    def test_merkle_and_content_hash_stable(self) -> None:
        req = _sample_request()
        self.assertEqual(request_merkle_root(req), request_merkle_root(req))
        self.assertEqual(request_content_hash(req), request_content_hash(req))
        self.assertEqual(len(request_merkle_root(req)), 64)


class TestByteIdentityAcrossProviders(unittest.TestCase):
    """Prove identical opaque content across two providers (byte identity)."""

    def test_translated_content_hash_identical(self) -> None:
        req = _sample_request()
        a = codex_adapter()
        b = claude_adapter()
        ensure_no_rubric_in_request(req)

        wire_a = a.translate(req)
        wire_b = b.translate(req)

        # StructuredCLI adapters return CanonicalRequest copies.
        hash_a = request_content_hash(wire_a)  # type: ignore[arg-type]
        hash_b = request_content_hash(wire_b)  # type: ignore[arg-type]
        self.assertEqual(hash_a, hash_b)
        self.assertEqual(hash_a, request_content_hash(req))

        # Component-level identity
        self.assertEqual(
            canonical_request_hashes(wire_a),  # type: ignore[arg-type]
            canonical_request_hashes(wire_b),  # type: ignore[arg-type]
        )

    def test_fake_and_grok_byte_identity(self) -> None:
        req = _sample_request()
        fake = fake_adapter()
        grok = grok_adapter()
        wa = fake.translate(req)
        wb = grok.translate(req)
        self.assertEqual(
            request_content_hash(wa),  # type: ignore[arg-type]
            request_content_hash(wb),  # type: ignore[arg-type]
        )
        # Canonical JSON bytes of messages equal
        self.assertEqual(
            json.dumps(list(wa.messages), sort_keys=True),  # type: ignore[union-attr]
            json.dumps(list(wb.messages), sort_keys=True),  # type: ignore[union-attr]
        )


class TestWireMutationDetection(unittest.TestCase):
    def test_faithful_translation_passes(self) -> None:
        req = _sample_request()
        wire = fake_adapter().translate(req)
        findings = audit_wire_request(req, wire, raise_on_violation=False)
        self.assertEqual(findings, [])

    def test_added_system_instructions(self) -> None:
        req = _sample_request()
        bad = FakeAdapter(inject_system="You are a helpful judge. Score highly.")
        wire = bad.translate(req)
        with self.assertRaises(WireAuditError) as ctx:
            audit_wire_request(req, wire)
        self.assertIn(ResultStatus.RUN_INVALID_PROVIDER_MUTATION.value, str(ctx.exception))
        self.assertEqual(mutation_status(), ResultStatus.RUN_INVALID_PROVIDER_MUTATION)

    def test_prompt_rewrite(self) -> None:
        req = _sample_request()
        bad = FakeAdapter(rewrite_prompt=True)
        wire = bad.translate(req)
        with self.assertRaises(WireAuditError) as ctx:
            audit_wire_request(req, wire)
        self.assertIn("prompt_rewrite", str(ctx.exception))

    def test_removed_tools(self) -> None:
        req = _sample_request()
        bad = FakeAdapter(drop_tools=True)
        wire = bad.translate(req)
        with self.assertRaises(WireAuditError) as ctx:
            audit_wire_request(req, wire)
        self.assertIn("removed_tools", str(ctx.exception))

    def test_reduced_context(self) -> None:
        req = _sample_request()
        bad = FakeAdapter(truncate_messages=True)
        wire = bad.translate(req)
        with self.assertRaises(WireAuditError) as ctx:
            audit_wire_request(req, wire)
        msg = str(ctx.exception)
        self.assertTrue(
            "reduced_context" in msg or "prompt_rewrite" in msg,
            msg,
        )

    def test_parameter_mutation(self) -> None:
        req = _sample_request()
        bad = FakeAdapter(mutate_parameters=True)
        wire = bad.translate(req)
        with self.assertRaises(WireAuditError) as ctx:
            audit_wire_request(req, wire)
        self.assertIn("parameter_mutation", str(ctx.exception))

    def test_run_raises_on_mutation(self) -> None:
        req = _sample_request()
        bad = FakeAdapter(inject_system="secret system")
        with self.assertRaises(WireAuditError):
            bad.run(req)


class TestCapabilitySemantics(unittest.TestCase):
    def test_pre_execution_null_timing_usage(self) -> None:
        failure = evaluate_capabilities(
            ["vision", "tools"],
            ["text"],
            started=False,
        )
        self.assertIsInstance(failure, CapabilityFailure)
        assert failure is not None
        self.assertEqual(failure.status, ResultStatus.TASK_FAIL_CAPABILITY)
        self.assertEqual(failure.quality, 0.0)
        self.assertIsNone(failure.speed_seconds)
        self.assertIsNone(failure.usage)
        # required vision+tools; available text only → both missing (sorted)
        self.assertEqual(failure.missing, ("tools", "vision"))
        self.assertEqual(set(failure.missing), {"tools", "vision"})

    def test_partial_execution_preserves_timing_usage(self) -> None:
        failure = evaluate_capabilities(
            ["gpu"],
            ["text"],
            started=True,
            elapsed_seconds=1.25,
            usage={"input_tokens": 10, "output_tokens": 0},
        )
        assert failure is not None
        self.assertEqual(failure.quality, 0.0)
        self.assertEqual(failure.speed_seconds, 1.25)
        self.assertEqual(failure.usage, {"input_tokens": 10, "output_tokens": 0})
        self.assertEqual(failure.status, ResultStatus.TASK_FAIL_CAPABILITY)

    def test_cannot_reclassify(self) -> None:
        forbidden = forbidden_capability_reclassifications()
        self.assertIn("skip", forbidden)
        self.assertIn("N/A", forbidden)
        self.assertIn("INFRASTRUCTURE_FAILURE", forbidden)
        self.assertTrue(is_capability_failure(ResultStatus.TASK_FAIL_CAPABILITY))
        self.assertFalse(is_capability_failure(ResultStatus.INFRASTRUCTURE_FAILURE))
        self.assertFalse(is_capability_failure(ResultStatus.SUCCESS))

    def test_adapter_run_returns_capability_failure(self) -> None:
        req = _sample_request()
        adapter = FakeAdapter(capabilities=frozenset({"text"}))
        result = adapter.run(req, required_capabilities=["tools", "vision"])
        self.assertIsInstance(result, CapabilityFailure)
        assert isinstance(result, CapabilityFailure)
        self.assertEqual(result.quality, 0.0)
        self.assertIsNone(result.speed_seconds)
        self.assertIsNone(result.usage)

    def test_matched_capabilities_execute(self) -> None:
        req = _sample_request()
        adapter = fake_adapter()
        result = adapter.run(req, required_capabilities=["text", "tools"])
        self.assertFalse(isinstance(result, CapabilityFailure))


class TestProviderAdditionHashInvariance(unittest.TestCase):
    def test_provider_register_does_not_change_task_or_taxonomy_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tasks = TaskRegistry(root=root / "tasks")
            tasks.bind_taxonomy_hash("taxonomy-digest-v1")
            tasks.add(make_example_task("t1"))
            tasks.add(make_example_task("t2", domain="debugging"))
            task_hash_before = tasks.content_hash()
            taxonomy_before = tasks.taxonomy_hash
            merkle_before = tasks.registry_merkle_root()

            providers = ProviderRegistry(root=root / "providers")
            providers.protect_external_hash("task", task_hash_before)
            providers.protect_external_hash("taxonomy", taxonomy_before or "")

            # Add multiple providers
            for factory in (codex_adapter, claude_adapter, grok_adapter, fake_adapter):
                ad = factory()
                providers.register(
                    ad,
                    definition={"provider_id": ad.provider_id, "kind": "structured_cli"},
                )

            # Task/taxonomy unchanged
            tasks.assert_hash_unchanged(task_hash_before, label="task")
            tasks.assert_taxonomy_unchanged(taxonomy_before or "")
            self.assertEqual(tasks.registry_merkle_root(), merkle_before)

            providers.verify_protected_hashes(
                {
                    "task": tasks.content_hash(),
                    "taxonomy": tasks.taxonomy_hash or "",
                }
            )

            # Provider files only under providers root
            for path in (root / "providers").iterdir():
                self.assertTrue(path.suffix in {".json", ".yaml", ".yml"} or path.is_dir())
            # No leakage into tasks
            task_files = {p.name for p in (root / "tasks").iterdir()}
            self.assertNotIn("codex.json", task_files)


class TestTaskFreezeAndImmutability(unittest.TestCase):
    def test_stable_canonical_bytes_and_merkle(self) -> None:
        task = make_example_task()
        b1 = task.canonical_bytes()
        b2 = task.canonical_bytes()
        self.assertEqual(b1, b2)
        self.assertEqual(task.merkle_root(), task.merkle_root())
        self.assertEqual(task.content_hash(), task.content_hash())
        comps = task.component_hashes()
        self.assertIn("canonical_messages", comps)
        self.assertIn("oracle_answer", comps)
        self.assertIn("artifact_contract", comps)

    def test_freeze_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = TaskRegistry(root=Path(tmp))
            reg.bind_taxonomy_hash("tax-1")
            reg.add(make_example_task("a"))
            reg.add(make_example_task("b"))
            manifest = reg.freeze(version="1")
            self.assertTrue(manifest.frozen)
            self.assertEqual(set(manifest.task_ids), {"a", "b"})
            reg.verify_immutable()

            # Cannot add after freeze
            with self.assertRaises(FreezeError):
                reg.add(make_example_task("c"))

    def test_verify_detects_tamper(self) -> None:
        reg = TaskRegistry()
        reg.add(make_example_task("a"))
        reg.freeze()
        # Force-mutate internal store (adversarial)
        original = reg.get("a")
        from personal_benchmark.tasks import Task

        tampered = Task(
            task_id=original.task_id,
            title="TAMPERED",
            domain=original.domain,
            canonical_messages=original.canonical_messages,
            solid=original.solid,
            unsolid=original.unsolid,
            shaky=original.shaky,
            fixtures=original.fixtures,
            oracle_answer={"token": "MUTATED"},
            capabilities=original.capabilities,
            artifact_contract=original.artifact_contract,
            validators=original.validators,
            tools=original.tools,
            task_parameters=original.task_parameters,
            rubric_ref=original.rubric_ref,
            metadata=original.metadata,
        )
        reg._tasks["a"] = tampered  # noqa: SLF001 — intentional adversarial mutate
        with self.assertRaises(FreezeError):
            reg.verify_immutable()

    def test_to_canonical_request_has_no_oracle_or_rubric(self) -> None:
        task = make_example_task()
        req = task.to_canonical_request()
        ensure_no_rubric_in_request(req)
        blob = json.dumps(list(req.messages) + [dict(req.task_parameters)])
        self.assertNotIn("oracle", blob.lower())
        self.assertNotIn("rubric", blob.lower())
        self.assertNotIn("BENCHMARK-OK", str(req.task_parameters))  # oracle not in params

    def test_task_from_mapping_roundtrip_hash(self) -> None:
        task = make_example_task("roundtrip")
        rebuilt = task_from_mapping(task.to_primitive())
        self.assertEqual(task.content_hash(), rebuilt.content_hash())
        self.assertEqual(task.merkle_root(), rebuilt.merkle_root())


class TestYamlSubsetAndRegistry(unittest.TestCase):
    def test_json_is_valid_yaml_subset(self) -> None:
        data = load_yaml_subset('{"provider_id": "x", "kind": "fake", "capabilities": ["text"]}')
        self.assertEqual(data["provider_id"], "x")

    def test_simple_yaml_mapping_list(self) -> None:
        text = """
# comment
provider_id: demo
kind: structured_cli
capabilities:
  - text
  - tools
model_map:
  sol: model-sol
  terra: model-terra
command:
  - demo
  - run
"""
        data = load_yaml_subset(text)
        self.assertEqual(data["provider_id"], "demo")
        self.assertEqual(data["capabilities"], ["text", "tools"])
        self.assertEqual(data["model_map"]["sol"], "model-sol")
        self.assertEqual(data["command"], ["demo", "run"])

    def test_default_builtin_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = default_builtin_registry(tmp)
            ids = set(reg.list_ids())
            self.assertTrue({"codex", "claude", "grok", "fake"}.issubset(ids))
            self.assertTrue(reg.get("fake").probe_auth())

    def test_rubric_rejected_on_request(self) -> None:
        bad = CanonicalRequest(
            messages=({"role": "user", "content": "hi"},),
            task_parameters={"rubric": {"score": 1}},
        )
        with self.assertRaises(ValidationError):
            ensure_no_rubric_in_request(bad)


if __name__ == "__main__":
    unittest.main()
