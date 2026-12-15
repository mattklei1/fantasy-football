#!/usr/bin/env python3
"""One-off: the regular season just locked - pulls everything needed
for a written bracket + matchups recap:
  - Final regular-season standings (real seed order: actual_win_pct
    desc, points_for desc - this league's real playoff_seed_tie_rule),
    with real owner names.
  - Regular-season LAST PLACE (ranked the same way, at week =
    reg_season_count - NOT teams.final_standing, which reflects the
    separate toilet-bowl consolation bracket, not regular-season finish -
    see history_data.get_hall_of_fame's own last-place-finishes comment
    for why that distinction matters).
  - The real playoff round-1 matchups (whatever week comes right after
    reg_season_count), with each matchup's two teams' season records/PF.

Read-only - writes nothing, sends nothing.

Usage: python scripts/final_bracket_recap.py
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import db, history_snapshot
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season
from fantasy_football.metrics.pipeline import compute_and_store_lineup_efficiency, compute_and_store_season_metrics


def main() -> int:
    client = ESPNClient()
    current_season = client.credentials.current_season

    with history_snapshot.restore() as db_path:
        db.DB_PATH = db_path
        conn = sqlite3.connect(db_path)

        print(f"Ingesting current season {current_season}...")
        ingest_season(conn, client, current_season, log=print)
        compute_and_store_season_metrics(conn, current_season)
        compute_and_store_lineup_efficiency(conn, current_season)

        meta_row = conn.execute(
            "SELECT reg_season_count, current_week, median_scoring FROM seasons WHERE season_id = ?",
            (current_season,),
        ).fetchone()
        reg_season_count, current_week, median_scoring = meta_row
        print(f"reg_season_count={reg_season_count} current_week={current_week} median_scoring={bool(median_scoring)}")

        standings = conn.execute(
            f"""
            SELECT m.team_pk, t.team_name, {db.manager_full_name_sql('mgr')} AS owner,
                   m.matchup_wins, m.matchup_losses, m.matchup_ties,
                   m.median_wins, m.median_losses, m.median_ties,
                   m.actual_win_pct, m.points_for
            FROM metrics_weekly m
            JOIN teams t ON t.id = m.team_pk
            {db.primary_owner_join_sql('t', mgr_alias='mgr', owner_alias='primary_owner')}
            WHERE m.season_id = ? AND m.week = ?
            ORDER BY m.actual_win_pct DESC, m.points_for DESC
            """,
            (current_season, reg_season_count),
        ).fetchall()

        print(f"\n=== FINAL REGULAR-SEASON STANDINGS (seed order) ===")
        for i, r in enumerate(standings, start=1):
            team_pk, team_name, owner, mw, ml, mt, medw, medl, medt, win_pct, pf = r
            record = f"{mw}-{ml}"
            if median_scoring:
                record += f"-{medw}-{medl}"
            print(f"  Seed {i}: {owner} ({team_name}) {record} PF={pf:.1f} win_pct={win_pct:.3f}")

        last_place = standings[-1]
        print(f"\n=== LAST PLACE (regular season) ===")
        print(f"  {last_place[2]} ({last_place[1]}) - PF={last_place[10]:.1f}")

        playoff_week = reg_season_count + 1
        print(f"\n=== PLAYOFF ROUND 1 MATCHUPS (week {playoff_week}) ===")
        matchups = conn.execute(
            """
            SELECT m.week, m.matchup_type, m.is_playoff,
                   th.team_name AS home_name, {owner_h} AS home_owner,
                   ta.team_name AS away_name, {owner_a} AS away_owner,
                   m.home_team_pk, m.away_team_pk
            FROM matchups m
            JOIN teams th ON th.id = m.home_team_pk
            JOIN teams ta ON ta.id = m.away_team_pk
            {join_h}
            {join_a}
            WHERE m.season_id = ? AND m.week = ?
            """.format(
                owner_h=db.manager_full_name_sql("mgr_h"),
                owner_a=db.manager_full_name_sql("mgr_a"),
                join_h=db.primary_owner_join_sql("th", mgr_alias="mgr_h", owner_alias="owner_h"),
                join_a=db.primary_owner_join_sql("ta", mgr_alias="mgr_a", owner_alias="owner_a"),
            ),
            (current_season, playoff_week),
        ).fetchall()

        standings_by_pk = {r[0]: r for r in standings}
        seed_by_pk = {r[0]: i + 1 for i, r in enumerate(standings)}

        if not matchups:
            print("  No matchup rows yet for this week - ESPN may not have generated the bracket yet.")
        else:
            for row in matchups:
                week, mtype, is_playoff, home_name, home_owner, away_name, away_owner, home_pk, away_pk = row
                home_seed = seed_by_pk.get(home_pk, "?")
                away_seed = seed_by_pk.get(away_pk, "?")
                home_s = standings_by_pk.get(home_pk)
                away_s = standings_by_pk.get(away_pk)
                print(
                    f"  [{mtype}] Seed {home_seed} {home_owner} ({home_name}) "
                    f"PF={home_s[10]:.1f} vs Seed {away_seed} {away_owner} ({away_name}) PF={away_s[10]:.1f}"
                )

    return 0


if __name__ == "__main__":
    sys.exit(main())
