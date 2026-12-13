#!/usr/bin/env python3
"""One-off diagnostic: user flagged Max Coffey's reported finals_appearances
(4, from scripts/goat_ranking.py / history_data.get_hall_of_fame()) as
suspiciously high - a direct query of history_snapshot/league_history.db
(seasons 2015-2025 only) shows just 3 real final_standing<=2 rows for him
(2017 champion, 2018 runner-up, 2022 runner-up). The 4th must be coming
from the CURRENT in-progress season (2026), which get_hall_of_fame()
also includes once it's live-ingested on top of the snapshot - this
script dumps every 2026 team's raw teams.final_standing to check for
ESPN's known mid-season quirk (final_standing not actually meaningful,
sometimes 0 or otherwise <=2, until the season's playoffs actually
finish) feeding a false "finals appearance" into the aggregation.

Read-only - writes nothing, sends nothing.

Usage: python scripts/diagnose_final_standing_bug.py
"""
from __future__ import annotations

import sqlite3
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from fantasy_football import db, history_snapshot
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season


def main() -> int:
    client = ESPNClient()
    current_season = client.credentials.current_season

    with history_snapshot.restore() as db_path:
        db.DB_PATH = db_path
        conn = sqlite3.connect(db_path)

        print(f"Ingesting current season {current_season}...")
        ingest_season(conn, client, current_season, log=print)

        print(f"\n=== Raw teams.final_standing for season {current_season} (in progress) ===")
        rows = conn.execute(
            "SELECT id, team_name, final_standing, standing, wins, losses, ties FROM teams WHERE season_id = ? ORDER BY final_standing",
            (current_season,),
        ).fetchall()
        for r in rows:
            print(f"  team_pk={r[0]} {r[1]!r}: final_standing={r[2]} standing={r[3]} record={r[4]}-{r[5]}-{r[6]}")

        print(f"\n=== Max Coffey's teams across ALL seasons (final_standing<=2 highlighted) ===")
        coffey_rows = conn.execute(
            """
            SELECT t.season_id, t.team_name, t.final_standing, t.standing
            FROM teams t
            JOIN team_owners o ON o.team_pk = t.id
            JOIN managers m ON m.manager_id = o.manager_id
            WHERE m.first_name = 'Max' AND m.last_name = 'Coffey'
            ORDER BY t.season_id
            """
        ).fetchall()
        for r in coffey_rows:
            flag = " <-- final_standing<=2" if r[2] is not None and r[2] <= 2 else ""
            print(f"  season={r[0]} team={r[1]!r} final_standing={r[2]} standing={r[3]}{flag}")

        print(f"\n=== Matthew Katz's teams across ALL seasons (final_standing<=2 highlighted) ===")
        katz_rows = conn.execute(
            """
            SELECT t.season_id, t.team_name, t.final_standing, t.standing
            FROM teams t
            JOIN team_owners o ON o.team_pk = t.id
            JOIN managers m ON m.manager_id = o.manager_id
            WHERE m.first_name = 'Matthew' AND m.last_name = 'Katz'
            ORDER BY t.season_id
            """
        ).fetchall()
        for r in katz_rows:
            flag = " <-- final_standing<=2" if r[2] is not None and r[2] <= 2 else ""
            print(f"  season={r[0]} team={r[1]!r} final_standing={r[2]} standing={r[3]}{flag}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
