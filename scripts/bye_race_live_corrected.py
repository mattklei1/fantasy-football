#!/usr/bin/env python3
"""One-off corrected bye-race (and full seed-distribution) calculation.

User flagged that the standard simulation's bye-race odds for Nethercutt
(~24%) didn't look right given his real week 14 matchup looked like a
near-certain loss (ESPN's own live projection already had him down
~24 points, 126.1 vs 149.9, confirmed via scripts/
diagnose_nethercutt_week14.py). Root cause: metrics.playoff_sim.
simulate_season resamples the CURRENT in-progress week's score from
EACH team's full-SEASON stdev around a Roster-Strength-driven mean - a
documented "deliberate v1 simplification" that ignores the real,
already-mostly-decided live scoreboard entirely.

This script corrects that for THIS ONE question only (does not touch
the shared metrics/playoff_sim.py engine or the live Playoff Odds page -
user explicitly asked for a one-off number, not a core-engine change):
for the CURRENT week only, every team's score is resampled from
Normal(live_projected, live_remaining_stdev) - the same live-remaining-
uncertainty scaling dashboard_data._live_remaining_stdev already uses
for the Matchups page's live win probability - instead of the full-
season Roster-Strength prior. Every other already-completed week's real
record/points stays exactly as-is.

Read-only - writes nothing, sends nothing.

Usage: python scripts/bye_race_live_corrected.py
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import db, history_snapshot
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season
from fantasy_football.metrics import loaders as metric_loaders
from fantasy_football.metrics.pipeline import compute_and_store_season_metrics
from fantasy_football.metrics.playoff_sim import rank_teams

N_SIMS = 20_000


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
            "SELECT reg_season_count, current_week, median_scoring FROM seasons WHERE season_id = ?",
            (current_season,),
        ).fetchone()
        reg_season_count, current_week, median_scoring_raw = meta_row
        median_scoring = bool(median_scoring_raw)
        print(f"Week {current_week} of {reg_season_count}, median_scoring={median_scoring}")

        team_state, remaining_matchups = metric_loaders.load_playoff_sim_state(conn, current_season)
        if remaining_matchups.empty or remaining_matchups["week"].min() != current_week:
            print("Current week isn't the next remaining week in the DB - aborting (ingest may be stale).")
            return 1
        this_week_matchups = remaining_matchups[remaining_matchups["week"] == current_week]
        if remaining_matchups["week"].nunique() > 1:
            print(
                f"[warn] {remaining_matchups['week'].nunique()} weeks remain, not just the current one - "
                "this corrected calc only re-models week "
                f"{current_week} live; later weeks still use the standard full-season projection via "
                "the normal simulate_season() path, not reproduced here. Treat this as a week-"
                f"{current_week}-only sensitivity check, not the final answer, if more than 1 week remains."
            )

        team_pks = team_state["team_pk"].tolist()
        pos = {pk: i for i, pk in enumerate(team_pks)}
        n_teams = len(team_pks)

        # Real live score + ESPN's own live-adjusted projected total for
        # every team this week, straight from ESPN (not DB-cached).
        league = client.get_league(current_season)
        team_pk_by_espn_id = dict(
            conn.execute("SELECT espn_team_id, id FROM teams WHERE season_id = ?", (current_season,)).fetchall()
        )
        live_score: dict[int, float] = {}
        live_proj: dict[int, float] = {}
        names: dict[int, str] = {}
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
                live_score[team_pk] = score or 0.0
                live_proj[team_pk] = proj or 0.0
                names[team_pk] = team.team_name

        full_stdev = dict(zip(team_state["team_pk"], team_state["score_stdev"]))

        week_expected = np.zeros(n_teams)
        week_stdev = np.zeros(n_teams)
        for pk in team_pks:
            i = pos[pk]
            proj = live_proj.get(pk, 0.0)
            score_so_far = live_score.get(pk, 0.0)
            week_expected[i] = proj if proj > 0 else full_stdev.get(pk, 20.0)  # fallback: shouldn't trigger in-season
            fs = full_stdev.get(pk, 20.0)
            if proj <= 0:
                week_stdev[i] = fs
            else:
                fraction_remaining = max(0.0, (proj - score_so_far) / proj)
                week_stdev[i] = 0.0 if fraction_remaining <= 0 else fs * max(0.15, fraction_remaining ** 0.5)

        rng = np.random.default_rng(0)
        sim_scores = rng.normal(loc=week_expected[:, None], scale=week_stdev[:, None], size=(n_teams, N_SIMS))
        sim_scores = np.clip(sim_scores, 0, None)

        matchup_wins = np.zeros((n_teams, N_SIMS))
        for row in this_week_matchups.itertuples():
            hi, ai = pos[row.home_team_pk], pos[row.away_team_pk]
            home_win = sim_scores[hi] > sim_scores[ai]
            matchup_wins[hi] += home_win
            matchup_wins[ai] += ~home_win

        median_wins = np.zeros((n_teams, N_SIMS))
        if median_scoring:
            week_median = np.median(sim_scores, axis=0)
            median_wins = (sim_scores > week_median[None, :]).astype(float)

        base_matchup_wins = team_state["matchup_wins"].to_numpy(dtype=float)
        base_matchup_losses = team_state["matchup_losses"].to_numpy(dtype=float)
        base_matchup_ties = team_state["matchup_ties"].to_numpy(dtype=float)
        base_median_wins = team_state["median_wins"].to_numpy(dtype=float)
        base_median_losses = team_state["median_losses"].to_numpy(dtype=float)
        base_points_for = team_state["points_for"].to_numpy(dtype=float)

        final_matchup_win_equiv = base_matchup_wins[:, None] + 0.5 * base_matchup_ties[:, None] + matchup_wins
        if median_scoring:
            final_combined_win_equiv = final_matchup_win_equiv + base_median_wins[:, None] + median_wins
            win_pct = final_combined_win_equiv / (reg_season_count * 2)
        else:
            win_pct = final_matchup_win_equiv / reg_season_count
        final_points_for = base_points_for[:, None] + sim_scores

        seed_counts = np.zeros((n_teams, n_teams), dtype=int)
        for s in range(N_SIMS):
            win_pct_s = {i: win_pct[i, s] for i in range(n_teams)}
            pf_s = {i: final_points_for[i, s] for i in range(n_teams)}
            seed_order = rank_teams(list(range(n_teams)), win_pct_s, pf_s)
            for rank, team_i in enumerate(seed_order):
                seed_counts[team_i, rank] += 1

        print(f"\n=== LIVE-CORRECTED seed odds for week {current_week} (n_sims={N_SIMS}) ===")
        order = np.argsort(-seed_counts[:, 1])  # sort by seed-2 (bye) odds, most relevant to this question
        for i in order:
            pk = team_pks[i]
            name = names.get(pk, f"team_pk={pk}")
            dist = " ".join(f"S{r+1}={seed_counts[i, r] / N_SIMS * 100:.1f}%" for r in range(6))
            print(f"  {name}: live_score={live_score.get(pk, 0):.1f} live_proj={live_proj.get(pk, 0):.1f} | {dist}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
