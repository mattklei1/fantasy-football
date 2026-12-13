"""TEMPORARY PAGE: tracks the league's points-for ($ side bet) race for
the full regular season - current cumulative PF (through the last
completed week) plus this week's live score/projection, a full-season
projected final total (Monte Carlo, same Roster-Strength-driven
methodology as the Playoff Odds page), and each team's odds of actually
winning the race. Numbered 10_ so it sits at the end of the sidebar and
can be deleted later without renumbering any other page - remove this
file (and dashboard_data.get_pf_race_simulation /
metrics.playoff_sim.simulate_pf_race, if nothing else uses them by
then) once the regular season ends and the race is decided."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from fantasy_football import dashboard_data as dd
from fantasy_football import ui_common as ui

st.set_page_config(page_title="PF Race", page_icon="💰", layout="wide")
ui.inject_css()

season, _ = ui.render_sidebar()

st.title("Points-For Race")
st.caption(
    "🚧 Temporary page - tracks the season-long points-for side bet. Current total includes this "
    "week's live score; projected final total simulates the rest of the regular season (same "
    "Roster-Strength-driven Monte Carlo as the Playoff Odds page)."
)

meta = dd.get_season_meta(season)
if not meta:
    st.info("No data for this season yet.")
    st.stop()

reg_season_count = meta.get("reg_season_count") or 1
current_week = meta.get("current_week") or 1
latest_metrics_week = dd.get_latest_metrics_week(season)

standings = dd.get_standings(season, through_week=latest_metrics_week) if latest_metrics_week else pd.DataFrame()
pf_sim = dd.get_pf_race_simulation(season)

if pf_sim.empty:
    st.info("Not enough data yet - need at least one completed regular-season week to simulate from.")
    st.stop()

season_pf_by_team = (
    dict(zip(standings["team_pk"], standings["points_for"])) if not standings.empty else {}
)

season_in_progress = current_week <= reg_season_count
live_score_by_team: dict[int, float] = {}
live_proj_by_team: dict[int, float] = {}
if season_in_progress:
    live_df = dd.get_live_box_scores(season, current_week)
    for row in live_df.itertuples():
        live_score_by_team[row.home_team_pk] = row.home_score
        live_score_by_team[row.away_team_pk] = row.away_score
        live_proj_by_team[row.home_team_pk] = row.home_projected
        live_proj_by_team[row.away_team_pk] = row.away_projected

table = pf_sim.copy()
table["Season PF"] = table["team_pk"].map(season_pf_by_team).fillna(0.0)
table["This Wk Live"] = table["team_pk"].map(live_score_by_team).fillna(0.0)
table["This Wk Proj"] = table["team_pk"].map(live_proj_by_team).fillna(0.0)
table["Current Total"] = table["Season PF"] + table["This Wk Live"]
table["Projected Final"] = table["mean_final_points_for"]
table["Odds to Win"] = (table["pf_race_win_pct"] * 100).round(1)

table = table.sort_values("Odds to Win", ascending=False).reset_index(drop=True)
table.insert(0, "Rank", table.index + 1)

for col in ("Season PF", "This Wk Live", "This Wk Proj", "Current Total", "Projected Final"):
    table[col] = table[col].round(1)

display_cols = {
    "Rank": "Rank",
    "team_name": "Team",
    "manager_name": "Owner",
    "Current Total": "Current Total",
    "Projected Final": "Projected Final",
    "Odds to Win": "Odds to Win %",
}
if season_in_progress:
    display_cols = {
        "Rank": "Rank", "team_name": "Team", "manager_name": "Owner",
        "Season PF": f"PF thru Wk {latest_metrics_week or 0}", "This Wk Live": f"Wk {current_week} Live",
        "This Wk Proj": f"Wk {current_week} Proj", "Current Total": "Current Total",
        "Projected Final": "Projected Final", "Odds to Win": "Odds to Win %",
    }

display = table.rename(columns=display_cols)[list(display_cols.values())]

leader = table.iloc[0]
st.metric(
    f"🏆 Leading: {leader['manager_name']}",
    f"{leader['Current Total']:.1f} pts",
    f"{leader['Odds to Win']:.1f}% to win it",
)

st.markdown(display.to_html(escape=False, index=False, classes="ff-table"), unsafe_allow_html=True)

st.caption(
    "Projected Final simulates every remaining regular-season game for every team (10,000 trials), "
    "so it already accounts for weeks beyond this one, not just this week finishing as projected. "
    "Odds to Win is the share of those trials where this team ends the regular season with the "
    "single highest total (ties split credit evenly)."
)
