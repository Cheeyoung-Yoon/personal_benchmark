# Seven-model smoke boundary

The smoke fixture is deliberately not a benchmark task. Every model reads the
same local nonce, returns a small structured response, and writes one JSON
artifact inside an isolated workspace. Smoke records use `run_kind=smoke`,
`scorable=false`, no quality score, and no leaderboard eligibility.

The initial campaign admits exactly one call for each profile: Sol, Terra, Luna,
Opus, Sonnet, Haiku, and Grok 4.5. A duplicate or eighth call is rejected. A new
campaign is possible only through an explicit `--new-campaign` action and a new
campaign identifier.

Real smoke calls should run only after the fake-provider and integration suites
pass. A failed authentication probe, unavailable requested model, or absent
provider executable is recorded as a precise blocker rather than hidden or
reclassified as a successful smoke.

