#!/usr/bin/env python3
"""One-off: now that regular-season seeding is fully locked, simulates
just the 6-team single-elimination bracket (no more regular-season
uncertainty left to model) using each team's CURRENT Roster Strength
(dampened the same way metrics.playoff_sim.simulate_season already
does for its own bracket-sampling phase - games_played=14 for every
team now that the season is over) as the expected score, with each
team's own real season score_stdev - i.e. "who's playing well right
now," not last month's averages.

Reports, for each team: this week's (round 1) win probability (only
meaningful for seeds 3-6, who actually play this week - seeds 1-2 are
on a bye), odds to REACH THE FINALS (win their semifinal - including
seeds 1-2, whose only game is the semi), and odds to WIN THE
CHAMPIONSHIP.

Read-only - writes nothing, sends nothing.

Usage: python scripts/playoff_bracket_odds.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import db, history_snapshot, roster_strength_snapshots
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season
from fantasy_football.metrics import loaders as metric_loaders
from fantasy_football.metrics.pipeline import compute_and_store_season_metrics
from fantasy_football.metrics.playoff_sim import compute_score_stdev, dampen_prior_spread

N_SIMS = 50_000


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
        print(f"reg_season_count={reg_season_count} current_week={current_week}")

        standings = conn.execute(
            f"""
            SELECT m.team_pk, t.team_name, {db.manager_full_name_sql('mgr')} AS owner,
                   m.matchup_wins, m.matchup_losses, m.matchup_ties
            FROM metrics_weekly m
            JOIN teams t ON t.id = m.team_pk
            {db.primary_owner_join_sql('t', mgr_alias='mgr', owner_alias='primary_owner')}
            WHERE m.season_id = ? AND m.week = ?
            ORDER BY m.actual_win_pct DESC, m.points_for DESC
            """,
            (current_season, reg_season_count),
        ).fetchall()
        top6 = standings[:6]
        seed_pks = [r[0] for r in top6]  # index 0 = seed 1 ... index 5 = seed 6
        names = {r[0]: (r[1], r[2]) for r in top6}
        games_played = {r[0]: r[3] + r[4] + r[5] for r in top6}

        weekly_scores = metric_loaders.load_weekly_scores(conn, current_season)
        stdev_df = compute_score_stdev(weekly_scores[weekly_scores["team_pk"].isin(seed_pks)])
        stdev = dict(zip(stdev_df["team_pk"], stdev_df["score_stdev"]))

        prior_series = roster_strength_snapshots.get_smoothed_prior(
            conn, current_season, current_week, position_slot_counts, reg_season_count
        )
        if prior_series.empty:
            print("No Roster Strength prior available - cannot simulate.")
            return 1
        raw_prior = prior_series.reindex(seed_pks).to_numpy()
        gp_array = np.array([games_played[pk] for pk in seed_pks], dtype=float)
        expected = dampen_prior_spread(raw_prior, gp_array)
        stdev_array = np.array([stdev.get(pk, 20.0) for pk in seed_pks])

        print("\n=== Playoff team inputs (current Roster Strength-driven expected score) ===")
        for i, pk in enumerate(seed_pks):
            name, owner = names[pk]
            print(f"  Seed {i+1}: {owner} ({name}) expected={expected[i]:.1f} stdev={stdev_array[i]:.1f}")

        rng = np.random.default_rng(0)

        def sample(idx: int) -> np.ndarray:
            return np.clip(rng.normal(expected[idx], stdev_array[idx], size=N_SIMS), 0, None)

        s1, s2, s3, s4, s5, s6 = 0, 1, 2, 3, 4, 5  # positions in seed_pks

        round1_wins = np.zeros((6, N_SIMS), dtype=bool)
        reach_final = np.zeros((6, N_SIMS), dtype=bool)
        champion = np.zeros((6, N_SIMS), dtype=bool)

        score3, score6 = sample(s3), sample(s6)
        winner36 = np.where(score3 > score6, s3, s6)
        round1_wins[s3] = score3 > score6
        round1_wins[s6] = ~(score3 > score6)

        score4, score5 = sample(s4), sample(s5)
        winner45 = np.where(score4 > score5, s4, s5)
        round1_wins[s4] = score4 > score5
        round1_wins[s5] = ~(score4 > score5)

        score1 = sample(s1)
        score_w45 = np.where(
            winner45 == s4, sample(s4), sample(s5)
        )  # fresh draw for whichever team actually won round 1, per-trial
        semiA_is_seed1 = score1 > score_w45
        semiA_winner = np.where(semiA_is_seed1, s1, winner45)
        for i in range(6):
            reach_final[i] = semiA_winner == i

        score2 = sample(s2)
        score_w36 = np.where(winner36 == s3, sample(s3), sample(s6))
        semiB_is_seed2 = score2 > score_w36
        semiB_winner = np.where(semiB_is_seed2, s2, winner36)
        for i in range(6):
            reach_final[i] |= semiB_winner == i

        # Resample the final round per-trial for whichever team actually made it -
        # build by iterating the 6 possible identities rather than a vectorized
        # gather, since each team's (expected, stdev) differs.
        finalA_score = np.zeros(N_SIMS)
        finalB_score = np.zeros(N_SIMS)
        for i in range(6):
            mask_a = semiA_winner == i
            if mask_a.any():
                finalA_score[mask_a] = sample(i)[mask_a]
            mask_b = semiB_winner == i
            if mask_b.any():
                finalB_score[mask_b] = sample(i)[mask_b]

        champ_is_a = finalA_score > finalB_score
        champion_idx = np.where(champ_is_a, semiA_winner, semiB_winner)
        for i in range(6):
            champion[i] = champion_idx == i

        print(f"\n=== THIS WEEK (Round 1) win probability (n_sims={N_SIMS}) ===")
        for i in (s3, s6, s4, s5):
            pk = seed_pks[i]
            name, owner = names[pk]
            print(f"  Seed {i+1} {owner} ({name}): {round1_wins[i].mean()*100:.1f}%")

        print(f"\n=== Odds to REACH THE FINALS ===")
        for i in range(6):
            pk = seed_pks[i]
            name, owner = names[pk]
            print(f"  Seed {i+1} {owner} ({name}): {reach_final[i].mean()*100:.1f}%")

        print(f"\n=== Odds to WIN THE CHAMPIONSHIP ===")
        for i in range(6):
            pk = seed_pks[i]
            name, owner = names[pk]
            print(f"  Seed {i+1} {owner} ({name}): {champion[i].mean()*100:.1f}%")

    return 0


if __name__ == "__main__":
    sys.exit(main())
