#!/usr/bin/env python3
"""One-off: right-now snapshot of the points-for race (same methodology
as pages/10_PF_Race.py / metrics.playoff_sim.simulate_pf_race), for
reporting directly in chat while the deployed Streamlit page is being
debugged separately.

Read-only - writes nothing, sends nothing.

Usage: python scripts/pf_race_now.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import db, history_snapshot, roster_strength_snapshots
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season
from fantasy_football.metrics import loaders as metric_loaders
from fantasy_football.metrics.pipeline import compute_and_store_season_metrics
from fantasy_football.metrics.playoff_sim import simulate_pf_race


def main() -> int:
    client = ESPNClient()
    current_season = client.credentials.current_season

    with history_snapshot.restore() as db_path:
        db.DB_PATH = db_path
        conn = sqlite3.connect(db_path)

        print(f"Ingesting current season {current_season}...")
        ingest_season(conn, client, current_season, log=print)
        compute_and_store_season_metrics(conn, current_season)

        meta_row = conn.execute(
            "SELECT reg_season_count, current_week, position_slot_counts FROM seasons WHERE season_id = ?",
            (current_season,),
        ).fetchone()
        reg_season_count, current_week, position_slot_counts_json = meta_row
        position_slot_counts = json.loads(position_slot_counts_json) if position_slot_counts_json else None

        team_state, remaining_matchups = metric_loaders.load_playoff_sim_state(conn, current_season)
        if team_state.empty:
            print("No completed regular-season week yet - nothing to simulate from.")
            return 0

        shrinkage_prior = None
        current_week_live_projection = None
        if position_slot_counts:
            prior_series = roster_strength_snapshots.get_smoothed_prior(
                conn, current_season, current_week, position_slot_counts, reg_season_count
            )
            if not prior_series.empty:
                reindexed = prior_series.reindex(team_state["team_pk"])
                if not reindexed.isna().any():
                    shrinkage_prior = reindexed.to_numpy()

            if not remaining_matchups.empty and remaining_matchups["week"].min() == current_week:
                optimal_points = metric_loaders.load_optimal_lineup_points(
                    conn, current_season, current_week, position_slot_counts
                )
                if not optimal_points.empty:
                    reindexed_optimal = optimal_points.reindex(team_state["team_pk"])
                    if not reindexed_optimal.isna().any():
                        current_week_live_projection = reindexed_optimal.to_numpy()

        sim = simulate_pf_race(
            team_state, remaining_matchups,
            shrinkage_prior=shrinkage_prior, current_week_live_projection=current_week_live_projection,
        ).set_index("team_pk")

        # Live this-week actual + projected score, straight from ESPN -
        # the production app's get_live_box_scores() does the same thing.
        live_score_by_team: dict[int, float] = {}
        live_proj_by_team: dict[int, float] = {}
        season_in_progress = current_week is not None and current_week <= reg_season_count
        if season_in_progress:
            league = client.get_league(current_season)
            team_pk_by_espn_id = dict(
                conn.execute(
                    "SELECT espn_team_id, id FROM teams WHERE season_id = ?", (current_season,)
                ).fetchall()
            )
            for bs in league.box_scores(current_week):
                for team, score, proj in (
                    (bs.home_team, bs.home_score, bs.home_projected),
                    (bs.away_team, bs.away_score, bs.away_projected),
                ):
                    if team is None:
                        continue
                    team_pk = team_pk_by_espn_id.get(team.team_id)
                    if team_pk is None:
                        continue
                    live_score_by_team[team_pk] = score or 0.0
                    live_proj_by_team[team_pk] = proj or 0.0

        names_df_rows = conn.execute(
            f"""
            SELECT t.id AS team_pk, t.team_name, {db.manager_full_name_sql('mgr')} AS owner
            FROM teams t
            {db.primary_owner_join_sql('t', mgr_alias='mgr', owner_alias='primary_owner')}
            WHERE t.season_id = ?
            """,
            (current_season,),
        ).fetchall()
        names = {r[0]: (r[1], r[2]) for r in names_df_rows}

        rows = []
        for team_pk, row in sim.iterrows():
            team_name, owner = names.get(team_pk, (f"team_pk={team_pk}", "(unknown)"))
            season_pf = row["current_points_for"]
            live_score = live_score_by_team.get(team_pk, 0.0)
            live_proj = live_proj_by_team.get(team_pk, 0.0)
            current_total = season_pf + live_score
            rows.append(
                (row["pf_race_win_pct"], owner, team_name, season_pf, live_score, live_proj,
                 current_total, row["mean_final_points_for"])
            )
        rows.sort(key=lambda r: r[0], reverse=True)

        print(f"\n=== POINTS-FOR RACE - live snapshot (week {current_week} of {reg_season_count}) ===")
        for win_pct, owner, team_name, season_pf, live_score, live_proj, current_total, proj_final in rows:
            print(
                f"  {owner} ({team_name}): PF thru last completed wk={season_pf:.1f} | "
                f"Wk{current_week} live={live_score:.1f} (proj {live_proj:.1f}) | "
                f"Current Total={current_total:.1f} | Projected Final={proj_final:.1f} | "
                f"Odds to Win={win_pct*100:.1f}%"
            )

    return 0


if __name__ == "__main__":
    sys.exit(main())
