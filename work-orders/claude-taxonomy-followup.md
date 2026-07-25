# Required corrections before lane completion

An integration inspection found requirements mismatches in the current draft.
Please correct them inside your existing exclusive ownership before finishing:

1. `MANDATORY_DOMAINS` must be exactly these 15 user-mandated domains (do not
   substitute a generic taxonomy):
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
2. A proposal must explicitly represent and validate: domain hierarchy,
   professional roles, work modes, abstract capabilities, artifact classes,
   objective observables, difficulty bands, natural language, solid/unsolid/shaky
   considerations, exclusions, and provider-bias risks. These may be family or
   use-case fields, but cannot be reduced to only title/description/tags.
3. Every frozen/merged item must retain stable item ID, content hash, all original
   proposers, review records and reviewer identities, merge rationale, wording
   changes, dissent plus severity, human resolution, source brief hash, version,
   and freeze timestamp. Persist human resolutions; do not merely accept them as
   an unrecorded freeze argument.
4. Remove accidental duplicate dataclass annotations (e.g. duplicate `version`).
5. The neutral brief must use the exact 15 domains above and meet its required
   inclusions/exclusions. Do not generate proposals.
6. Ensure `audit_proposal` detects prompts that *require or encourage*
   clarification as well as those defining it as success.
7. Add/adjust tests that prove these exact requirements, then rerun the lane suite.

Continue to edit only your original exclusive paths. Update the implementation
report with the corrections and fresh test count.

