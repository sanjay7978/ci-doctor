"""Streamlit dashboard over the CI Doctor run log.

Run with: streamlit run dashboard/app.py
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from ci_doctor import store
from ci_doctor.config import settings

st.set_page_config(page_title="CI Doctor stats", layout="wide")
st.title("CI Doctor stats")

db_path = st.sidebar.text_input("Database path", value=settings.db_path)
limit = st.sidebar.number_input("Recent runs to show", min_value=5, max_value=500, value=50)

if not Path(db_path).exists():
    st.info(f"No database at `{db_path}` yet. Run `ci-doctor fix ...` first.")
    st.stop()

conn = store.connect(db_path)
stats = store.summary(conn)
if stats["runs"] == 0:
    st.info("The database is empty. Run `ci-doctor fix ...` to log some runs.")
    st.stop()

cols = st.columns(5)
cols[0].metric("Runs", stats["runs"])
cols[1].metric("Fix rate", f"{stats['fix_rate']:.0%}", f"{stats['fixed']}/{stats['attempted']}")
cols[2].metric("Cheat rate", f"{stats['cheat_rate']:.0%}", f"{stats['cheat_runs']} runs")
cols[3].metric("Avg attempts (fixed)", stats["avg_attempts_fixed"])
cols[4].metric("Median time", f"{stats['median_seconds']:.0f}s")
st.caption(
    f"Tokens used: {stats['prompt_tokens']:,} prompt, {stats['completion_tokens']:,} completion"
)

left, right = st.columns(2)

with left:
    st.subheader("Fixed vs attempted by failure type")
    by_type = pd.DataFrame.from_dict(stats["by_type"], orient="index")
    if by_type.empty:
        st.write("No attempted runs yet.")
    else:
        st.bar_chart(by_type.rename(columns={"runs": "attempted"})[["attempted", "fixed"]])

with right:
    st.subheader("By model")
    by_model = pd.DataFrame.from_dict(stats["by_model"], orient="index")
    if by_model.empty:
        st.write("No attempted runs yet.")
    else:
        st.dataframe(by_model.rename(columns={"runs": "attempted"}))

st.subheader("Outcomes")
st.bar_chart(pd.Series(stats["by_outcome"], name="runs"))

st.subheader("Recent runs")
recent = pd.DataFrame(store.recent_runs(conn, int(limit)))
shown = [
    "created_at", "repo", "failure_type", "outcome", "attempts", "cheat_rejections",
    "model", "seconds", "pr_url", "comment_url",
]
st.dataframe(
    recent[[c for c in shown if c in recent.columns]],
    column_config={
        "pr_url": st.column_config.LinkColumn("PR"),
        "comment_url": st.column_config.LinkColumn("Comment"),
    },
    hide_index=True,
)
