"""Read-only Streamlit dashboard over the configured source of truth."""

from __future__ import annotations

import os
from pathlib import Path

from .storage import open_store


def dashboard_data(
    database: Path = Path(".pbench/state.sqlite"), *, database_url: str | None = None
) -> dict[str, object]:
    with open_store(database, database_url) as store:
        return {
            "counts": store.counts(),
            "smoke": store.rows("smoke_records"),
            "campaigns": store.rows("campaign_plans"),
            "design": store.rows("design_records"),
        }


def main() -> None:
    try:
        import streamlit as st  # type: ignore
    except ImportError as exc:
        raise SystemExit("Install dashboard dependencies: pip install -e '.[dashboard]'") from exc
    database = Path(os.environ.get("PBENCH_DATABASE", ".pbench/state.sqlite"))
    data = dashboard_data(database, database_url=os.environ.get("PBENCH_DATABASE_URL"))
    st.set_page_config(page_title="Personal Benchmark Readiness", layout="wide")
    st.title("Personal Benchmark — design and smoke readiness")
    counts = data["counts"]
    columns = st.columns(len(counts))
    for column, (name, count) in zip(columns, counts.items()):
        column.metric(name.replace("_", " ").title(), count)
    st.subheader("Smoke records (never scored)")
    st.dataframe(data["smoke"], use_container_width=True)
    st.subheader("Design provenance")
    st.dataframe(data["design"], use_container_width=True)
    st.caption("This release has no scoring or leaderboard view by design.")


if __name__ == "__main__":
    main()
