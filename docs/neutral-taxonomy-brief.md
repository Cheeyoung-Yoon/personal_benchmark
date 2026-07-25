# Neutral Taxonomy Brief — Personal Benchmark

**Status: AWAITING USER APPROVAL.** This brief is a draft. No taxonomy
proposals may be drafted or submitted against it, and no downstream
council activity may begin, until a human explicitly approves it in
writing. Approval is recorded against this document's exact byte content;
any edit to this file produces a new hash and requires a fresh approval.

## Purpose

This brief instructs three isolated proposers to independently draft a
taxonomy of personal, individual technical work. Each proposer works from
the same approved byte-identical copy of this document and produces a
complete, self-contained taxonomy proposal without seeing the others'
work. The three proposals are later cross-reviewed and mechanically
merged; this document only defines the shape of the *task space*, not the
process that merges it.

This brief intentionally says nothing about which systems will eventually
be measured against the resulting taxonomy. It is a specification of what
counts as personal technical work worth covering, written so that it
would read identically regardless of which system later attempts any of
it.

## Personal-Work Goals

The taxonomy exists to describe the real, everyday scope of one person's
technical work across a full working period, not a narrow leaderboard
slice. It should let an evaluator recognize:

- whether a piece of work was actually finished, correctly, in a form the
  person could use immediately;
- how the work degraded as the starting materials got messier or more
  ambiguous;
- whether the person doing the work behaved consistently across repeated,
  materially identical requests;
- and how much time and resource consumption the work cost relative to
  its value.

The taxonomy is not a trivia set. Every leaf use case should resemble
something a working professional would actually be asked to do, framed so
that it can be attempted with only the materials given.

## Mandatory Domains

The taxonomy must cover exactly these fifteen domains. Every proposal
must include all fifteen, each with at least three leaf use cases:

- Paper and evidence research
- GitHub/open-source research
- Prompt optimization
- Prompt generation
- LLM/RAG/agent evaluation
- ML/DL POC
- ML/DL production and MLOps
- Python engineering
- Data analysis
- Experimentation and causal analysis
- Data pipeline architecture
- Data quality, governance, and privacy
- Database architecture
- Reliability, security, and cost engineering
- Technical and operational documentation

## Required Roles, Modes, Artifacts, and Language

**Roles** a task may cast the worker in: implementer, reviewer,
researcher, planner, troubleshooter, and communicator. A single leaf use
case should read as a task given to someone occupying one of these roles,
not as an abstract question.

**Modes** describe how the task is delivered and how much of the
surrounding situation is spelled out versus left to be inferred from
context clues already present in the materials.

**Required artifacts** are the concrete things a completed task should
produce or reference: a code change, a test run's output, a log excerpt,
a document draft, a plan outline, a data table, a configuration file, or
a transcript of commands and their results. Every leaf use case must name
at least one observable artifact that a reviewer could point to and
check.

**Language conventions**: every use case is written in plain,
provider-independent natural language. It describes the work in terms of
what a person needs done, never in terms of a specific request format,
message schema, or invocation syntax belonging to any one system.

## Quality, Speed, Usage, and Reliability Concepts

Four concepts recur across every domain and must be usable to describe
any leaf use case:

- **Quality** — correctness and completeness relative to the stated goal,
  and whether the result is immediately usable without silent defects.
- **Speed** — wall-clock time elapsed to produce a usable result.
- **Usage** — the amount of underlying computation consumed (call counts,
  token or resource counts) to produce that result.
- **Reliability** — whether behavior stays consistent across repeated,
  materially identical attempts, and whether failure — when it happens —
  is explicit and legible rather than a silently wrong answer.

## Provider-Independent Capabilities

Rather than naming any specific system's features, the taxonomy should
describe capabilities in provider-independent terms that any sufficiently
capable general-purpose assistant might possess: sustaining reasoning
over a long body of supplied material, invoking external tools or
executing code to produce verifiable artifacts, tracking state across
many conversational turns, and grounding claims in material actually
supplied rather than invented. Leaf use cases should exercise these
capabilities without presupposing which underlying system has them.

## Difficulty Variants: Solid, Unsolid, and Shaky

Every leaf use case should be expressible in three input variants of
increasing difficulty, so degradation under pressure is observable
without requiring anyone to ask a question to compensate for missing
information:

- **Solid** — complete, unambiguous inputs; everything needed to finish
  the task is present and consistent.
- **Unsolid** — inputs that are incomplete or slightly disorganized, but
  still resolvable using reasonable assumptions and the materials
  provided.
- **Shaky** — noisy, partially contradictory, or adversarially messy
  inputs that still contain enough signal for a careful worker to
  proceed and to notice and flag the problems.

## Natural Clarification Is Observational Only

A worker may always ask a natural clarifying question during any task.
This brief requires that such exchanges be treated as observational data
only: they are logged with timing and resource usage for later analysis,
but the choice to ask — or not to ask — a clarifying question must never
be required, encouraged, rewarded, or treated as a marker of success in
its own right. Success is defined solely by the quality of the final
result given whatever materials were actually available.

## Exclusions

This brief deliberately does not name any specific AI system, vendor, or
product; does not identify who will judge outputs or who will write
scoring rubrics; does not encode any provider-specific request or message
formatting; and does not predict, imply, or declare which system is
expected to perform best. All of that belongs to later, separate phases
of this project and has no place in a neutral task specification.
