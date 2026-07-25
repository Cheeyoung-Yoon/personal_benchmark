# Provider plugin contract

This document defines the **provider boundary** for the personal benchmark
harness. Providers translate and execute **opaque** canonical requests. They
never receive rubrics, success criteria, oracle answers, or scoring guidance.

## Design principles

1. **Opaque requests only** — adapters accept `CanonicalRequest` (messages,
   tools, task parameters, fixture manifest, artifact contract).
2. **No rubric surface** — `ProviderAdapter.run` / `translate` / `execute` have
   no parameters for grading rules. Keys such as `rubric`, `success_criteria`,
   `score`, `judge`, and `oracle_answer` are rejected on the request path.
3. **Content integrity** — pre-translation SHA-256 component hashes cover
   messages, tools, parameters, fixture manifest, and artifact contract. A
   post-translation **wire audit** rejects mutations.
4. **Capability failures are hard** — missing capabilities are always
   `TASK_FAIL_CAPABILITY`, quality `0`, reliability-impacting, never skip/N/A/
   infrastructure.
5. **Registry confinement** — provider plugins live under a provider registry
   directory and **must not** mutate taxonomy or task registries.

## Adapter interface

```text
ProviderAdapter (ABC)
  probe_auth() -> bool
  resolve_model(requested: str) -> str
  declare_capabilities() -> frozenset[str]
  translate(request: CanonicalRequest) -> CanonicalRequest | Mapping
  execute(wire, *, model=None) -> ProviderExecution
  run(request, *, model=None, required_capabilities=None)
      -> ProviderExecution | CapabilityFailure
```

### Required behaviors

| Method | Contract |
|--------|----------|
| `probe_auth` | Non-destructive check that credentials/env are present |
| `resolve_model` | Map harness profiles (`sol`, `terra`, …) to native ids |
| `declare_capabilities` | Static capability set used for pre-flight matching |
| `translate` | Faithful wire form; **no** system injection, prompt rewrite, tool drop, context reduction, or task-parameter mutation |
| `execute` | Returns normalized `ProviderExecution` telemetry (timing, usage, events, artifacts) |

## Wire audit (`RUN_INVALID_PROVIDER_MUTATION`)

After translation, `audit_wire_request` compares the wire form to the original
canonical request and raises `WireAuditError` (status
`RUN_INVALID_PROVIDER_MUTATION`) when it detects:

- **added system instructions** — extra or novel `role=system` content
- **prompt rewrites** — original non-system message bodies missing
- **removed tools** — tool names dropped from the wire form
- **reduced context** — fewer messages or truncated content
- **parameter mutation** — task-content parameters / fixture manifest /
  artifact contract changed

## Capability mismatch semantics

When required capabilities are not declared:

| Field | Before execution | After partial execution |
|-------|------------------|-------------------------|
| `status` | `TASK_FAIL_CAPABILITY` | `TASK_FAIL_CAPABILITY` |
| `quality` | `0.0` | `0.0` |
| `speed_seconds` | `null` | actual elapsed |
| `usage` | `null` | actual usage |
| reliability | affected | affected |
| reclassify as skip/N/A/infra | **forbidden** | **forbidden** |

## Discovery

### Declarative files

Load `*.json` / `*.yaml` / `*.yml` from the provider registry directory via
`ProviderRegistry.load_definitions()`. YAML is a **conservative stdlib subset**
(JSON is always valid input; simple mappings, lists, and scalars are supported
without PyYAML).

### Entry points

External adapters register under the importlib group:

```text
personal_benchmark.providers
```

Each entry point must load a `ProviderAdapter` instance or a zero-arg callable /
class that produces one. Example `pyproject.toml`:

```toml
[project.entry-points."personal_benchmark.providers"]
myvendor = "my_package.adapters:build_adapter"
```

## Built-in adapters

| Id | Kind | Notes |
|----|------|-------|
| `codex` | structured CLI / ACP | OpenAI Codex-style command template |
| `claude` | structured CLI / ACP | Anthropic Claude CLI template |
| `grok` | structured CLI / ACP | xAI Grok CLI template |
| `fake` | deterministic | In-process adapter for integrity tests |

Factories: `codex_adapter()`, `claude_adapter()`, `grok_adapter()`,
`fake_adapter()`, `default_builtin_registry(root)`.

## Hash invariance

Adding or registering a provider **must not** change:

- task registry content hash / Merkle root
- taxonomy content hash (when bound)

`ProviderRegistry.protect_external_hash` / `verify_protected_hashes` and
`TaskRegistry.assert_hash_unchanged` exist to enforce this after registration.

## Phase interaction

Providers may be exercised only under **DESIGN** (definition work) and
**SMOKE** (exactly one non-scored call per initial profile). Scored candidate
runs, judges, and leaderboards are phase-gated elsewhere (`phase.py`).

## Schema

See `schemas/provider.schema.json` for the declarative definition shape.
