#!/usr/bin/env python3
"""One-off: this season's full playoff picture - real current
standings/seed, Monte Carlo playoff odds (reusing the exact same
methodology + Roster-Strength-driven inputs the live app's Playoff Odds
page and Weekly Recap use, commentary._playoff_sim_baseline), PLUS
seed-by-seed detail (exact probability of finishing in each numbered
seed - not just the app's playoff/bye/seed1/championship buckets) so
the 2nd-bye race and the final-playoff-spot race can be reported
precisely. Also reports the season points-for leaderboard (the
league's $250 side bet) with each team's end-of-season PF simulated
alongside the playoff odds.

Builds a throwaway, single-season temp DB - same pattern as
scripts/post_weekly_recap.py (current season only, not full history -
this question is only about THIS season).

Read-only - writes nothing, sends nothing.

Usage: python scripts/playoff_picture.py
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import commentary, db
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season
from fantasy_football.metrics.pipeline import compute_and_store_lineup_efficiency, compute_and_store_season_metrics
from fantasy_football.metrics.playoff_sim import (
    SUPPORTED_PLAYOFF_TEAM_COUNT,
    dampen_prior_spread,
    rank_teams,
    shrink_expected_score,
    simulate_bracket_once,
)
from fantasy_football.metrics.win_probability import expected_score

N_SIMS = 20_000
CURRENT_WEEK_LIVE_WEIGHT = 0.15  # mirrors metrics/playoff_sim.py's own constant


def _latest_completed_week(conn: sqlite3.Connection, season: int) -> int | None:
    row = conn.execute(
        "SELECT MAX(week) FROM weekly_team_scores WHERE season_id = ? AND completed = 1 AND is_playoff = 0",
        (season,),
    ).fetchone()
    return row[0] if row else None


def simulate_with_seed_detail(
    team_state: pd.DataFrame,
    remaining_matchups: pd.DataFrame,
    median_scoring: bool,
    reg_season_count: int,
    playoff_team_count: int = SUPPORTED_PLAYOFF_TEAM_COUNT,
    n_sims: int = N_SIMS,
    rng: np.random.Generator | None = None,
    shrinkage_games_played: np.ndarray | None = None,
    shrinkage_prior: np.ndarray | None = None,
    current_week_live_projection: np.ndarray | None = None,
) -> pd.DataFrame:
    """Same methodology as metrics.playoff_sim.simulate_season (kept as a
    local copy rather than editing the shared metrics module for a
    one-off analysis question), extended to also return: the exact
    per-seed finish probability (seed1_pct..seed6_pct, not just the
    app's playoff/bye/seed1 buckets), each team's simulated END-OF-SEASON
    points-for, and each team's probability of winning the PF race
    outright (for the league's $250 side bet)."""
    rng = rng if rng is not None else np.random.default_rng()
    team_pks = team_state["team_pk"].tolist()
    n_teams = len(team_pks)
    pos = {pk: i for i, pk in enumerate(team_pks)}

    raw_expected = expected_score(team_state["season_ppg"].to_numpy(), team_state["last3_ppg"].to_numpy())
    real_games_played = (
        team_state["matchup_wins"] + team_state["matchup_losses"] + team_state["matchup_ties"]
    ).to_numpy(dtype=float)
    games_played = (
        np.asarray(shrinkage_games_played, dtype=float) if shrinkage_games_played is not None else real_games_played
    )
    if shrinkage_prior is not None:
        dampened_prior = dampen_prior_spread(np.asarray(shrinkage_prior, dtype=float), games_played)
        prior = dampened_prior[:, None]
    else:
        prior = float(team_state["season_ppg"].mean())
    stdev = team_state["score_stdev"].to_numpy()

    matchup_wins = np.tile(team_state["matchup_wins"].to_numpy(dtype=float)[:, None], n_sims)
    matchup_losses = np.tile(team_state["matchup_losses"].to_numpy(dtype=float)[:, None], n_sims)
    matchup_ties = team_state["matchup_ties"].to_numpy(dtype=float)[:, None]
    median_wins = np.tile(team_state["median_wins"].to_numpy(dtype=float)[:, None], n_sims)
    median_losses = np.tile(team_state["median_losses"].to_numpy(dtype=float)[:, None], n_sims)
    median_ties = team_state["median_ties"].to_numpy(dtype=float)[:, None]
    points_for = np.tile(team_state["points_for"].to_numpy(dtype=float)[:, None], n_sims)

    sim_games_played = np.tile(games_played[:, None], n_sims).astype(float)
    sim_avg_games_played = np.tile(real_games_played[:, None], n_sims).astype(float)
    sim_points_for = np.tile(team_state["points_for"].to_numpy(dtype=float)[:, None], n_sims)

    if shrinkage_prior is not None:
        base_week_expected = np.tile(dampened_prior[:, None], n_sims)
    else:
        base_week_expected = shrink_expected_score(raw_expected[:, None], sim_games_played, prior)

    week_expected = base_week_expected
    if current_week_live_projection is not None:
        live = np.asarray(current_week_live_projection, dtype=float)[:, None]
        week_expected = (1 - CURRENT_WEEK_LIVE_WEIGHT) * week_expected + CURRENT_WEEK_LIVE_WEIGHT * live
    first_remaining_week = True

    for week in sorted(remaining_matchups["week"].unique()):
        if not first_remaining_week:
            if shrinkage_prior is not None:
                week_expected = base_week_expected
            else:
                running_season_ppg = sim_points_for / sim_avg_games_played
                week_expected = shrink_expected_score(running_season_ppg, sim_games_played, prior)
        first_remaining_week = False

        week_scores = rng.normal(loc=week_expected, scale=stdev[:, None], size=(n_teams, n_sims))
        week_scores = np.clip(week_scores, 0, None)
        points_for += week_scores
        sim_points_for += week_scores
        sim_games_played += 1
        sim_avg_games_played += 1

        if median_scoring:
            week_median = np.median(week_scores, axis=0)
            median_wins += week_scores > week_median[None, :]
            median_losses += week_scores < week_median[None, :]

        for row in remaining_matchups.loc[remaining_matchups["week"] == week].itertuples():
            hi, ai = pos[row.home_team_pk], pos[row.away_team_pk]
            home_win = week_scores[hi] > week_scores[ai]
            matchup_wins[hi] += home_win
            matchup_losses[hi] += ~home_win
            matchup_wins[ai] += ~home_win
            matchup_losses[ai] += home_win

    matchup_win_equiv = matchup_wins + 0.5 * matchup_ties
    if median_scoring:
        combined_win_equiv = matchup_win_equiv + median_wins + 0.5 * median_ties
        win_pct = combined_win_equiv / (reg_season_count * 2)
    else:
        win_pct = matchup_win_equiv / reg_season_count

    seed_counts = np.zeros((n_teams, playoff_team_count + 1), dtype=int)  # last col = missed playoffs
    championship_count = np.zeros(n_teams, dtype=int)

    for s in range(n_sims):
        win_pct_s = {i: win_pct[i, s] for i in range(n_teams)}
        points_for_s = {i: points_for[i, s] for i in range(n_teams)}
        seed_order = rank_teams(list(range(n_teams)), win_pct_s, points_for_s)

        for rank, team_i in enumerate(seed_order):
            if rank < playoff_team_count:
                seed_counts[team_i, rank] += 1
            else:
                seed_counts[team_i, playoff_team_count] += 1

        def sample_playoff_score(team_i: int) -> float:
            return max(0.0, rng.normal(week_expected[team_i, s], stdev[team_i]))

        champion_i = simulate_bracket_once(seed_order, sample_playoff_score)
        championship_count[champion_i] += 1

    pf_winner_idx = np.argmax(points_for, axis=0)
    pf_win_counts = np.bincount(pf_winner_idx, minlength=n_teams)

    result = pd.DataFrame({"team_pk": team_pks})
    for seed_num in range(1, playoff_team_count + 1):
        result[f"seed{seed_num}_pct"] = seed_counts[:, seed_num - 1] / n_sims
    result["missed_playoffs_pct"] = seed_counts[:, playoff_team_count] / n_sims
    result["playoff_pct"] = 1 - result["missed_playoffs_pct"]
    result["bye_pct"] = result["seed1_pct"] + result["seed2_pct"]
    result["championship_pct"] = championship_count / n_sims
    result["mean_final_points_for"] = points_for.mean(axis=1)
    result["pf_race_win_pct"] = pf_win_counts / n_sims
    return result


def main() -> int:
    client = ESPNClient()
    season = client.credentials.current_season

    with tempfile.TemporaryDirectory() as tmp_dir:
        db.DB_PATH = Path(tmp_dir) / "league.db"
        conn = sqlite3.connect(db.DB_PATH)
        db.init_db(conn)

        print(f"Ingesting season {season}...")
        ingest_season(conn, client, season, log=print)
        compute_and_store_season_metrics(conn, season)
        compute_and_store_lineup_efficiency(conn, season)

        week = _latest_completed_week(conn, season)
        if not week:
            print("No completed regular-season week yet.")
            return 0
        print(f"Latest completed week: {week}")

        team_state, remaining_matchups, median_scoring, reg_season_count, actual_baseline, sim_kwargs = (
            commentary._playoff_sim_baseline(conn, season, week)
        )
        if team_state is None:
            print("Playoff sim not available for this season's format.")
            return 0

        detail = simulate_with_seed_detail(
            team_state, remaining_matchups, median_scoring, reg_season_count, **sim_kwargs,
        )

        # Real current standings as of `week` (metrics_weekly), for the
        # real seed order and record/PF display - the sim above answers
        # "what are the odds from here", this answers "where do things
        # stand right now".
        names_df = pd.read_sql_query(
            f"""
            SELECT t.id AS team_pk, t.team_name, {db.manager_full_name_sql('mgr')} AS owner
            FROM teams t
            {db.primary_owner_join_sql('t', mgr_alias='mgr', owner_alias='primary_owner')}
            WHERE t.season_id = ?
            """,
            conn, params=(season,),
        )
        standings = pd.read_sql_query(
            """
            SELECT team_pk, matchup_wins, matchup_losses, matchup_ties,
                   median_wins, median_losses, median_ties,
                   actual_win_pct, points_for
            FROM metrics_weekly WHERE season_id = ? AND week = ?
            """,
            conn, params=(season, week),
        )
        standings = standings.merge(names_df, on="team_pk").merge(detail, on="team_pk")
        standings = standings.sort_values(["actual_win_pct", "points_for"], ascending=False).reset_index(drop=True)
        standings["real_seed"] = range(1, len(standings) + 1)

        reg_weeks_left = reg_season_count - week
        print(f"\nRegular season: {reg_season_count} weeks total, {reg_weeks_left} week(s) remaining after week {week}")
        print(f"Median scoring active: {median_scoring}")

        print("\n=== REAL CURRENT STANDINGS + PLAYOFF SIM (seed-by-seed) ===")
        for _, r in standings.iterrows():
            record = f"{int(r.matchup_wins)}-{int(r.matchup_losses)}"
            if median_scoring:
                record += f"-{int(r.median_wins)}-{int(r.median_losses)} (matchup-median)"
            seed_pcts = " ".join(f"S{n}={r[f'seed{n}_pct']*100:.1f}%" for n in range(1, SUPPORTED_PLAYOFF_TEAM_COUNT + 1))
            print(
                f"  Seed {r.real_seed}: {r.owner} ({r.team_name}) {record} PF={r.points_for:.1f} | "
                f"playoff={r.playoff_pct*100:.1f}% bye={r.bye_pct*100:.1f}% champ={r.championship_pct*100:.1f}% | {seed_pcts}"
            )

        print("\n=== RACE FOR THE 2ND BYE (seed 2) ===")
        bye_race = standings.sort_values("bye_pct", ascending=False)
        for _, r in bye_race.iterrows():
            print(f"  {r.owner} ({r.team_name}): bye_pct={r.bye_pct*100:.1f}% (seed1={r.seed1_pct*100:.1f}% seed2={r.seed2_pct*100:.1f}%) real_seed={r.real_seed}")

        print("\n=== RACE FOR THE FINAL PLAYOFF SPOT (seed 6) ===")
        bubble = standings.sort_values("playoff_pct", ascending=False)
        for _, r in bubble.iterrows():
            print(f"  {r.owner} ({r.team_name}): playoff_pct={r.playoff_pct*100:.1f}% real_seed={r.real_seed} PF={r.points_for:.1f}")

        print("\n=== SEASON POINTS-FOR RACE ($250 side bet) ===")
        pf_race = standings.sort_values("points_for", ascending=False)
        for _, r in pf_race.iterrows():
            print(
                f"  {r.owner} ({r.team_name}): current PF={r.points_for:.1f} | "
                f"projected final PF={r.mean_final_points_for:.1f} | win_race_pct={r.pf_race_win_pct*100:.1f}%"
            )

    return 0


if __name__ == "__main__":
    sys.exit(main())
