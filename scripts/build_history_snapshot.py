#!/usr/bin/env python3
"""Builds a committed, reusable SQLite snapshot of every FULLY COMPLETED
season (every season strictly before the current one - this league runs
one season at a time, so "before current" means "done, it never
changes again"). Writes to history_snapshot/league_history.db.

Why this exists: every one-off analysis script in scripts/ (highest_*,
grade_*, goat_ranking, etc.) was re-ingesting the ENTIRE 2015-present
history from ESPN's API from scratch, every single time, just to answer
one question - slow (multiple minutes, ESPN-rate-limit-bound) and
wasteful, since 2015-2025's data is permanently frozen. This script
commits that frozen portion ONCE (and again whenever a season just
finished), so later scripts can instead:

    shutil.copy("history_snapshot/league_history.db", tmp_path)
    conn = sqlite3.connect(tmp_path)
    ingest_season(conn, client, current_season, log=print)  # only ONE season hits ESPN
    compute_and_store_season_metrics(conn, current_season)

- a single-season ingest instead of a 12-season one. See
  fantasy_football/history_snapshot.py for a small helper that does
  exactly this copy-and-restore step.

Includes season metrics + lineup efficiency (compute_and_store_*) for
every snapshotted season, so the snapshot is immediately queryable by
history_data.py/dashboard_data.py-style code, not just raw ingest
tables.

Run this again (manually - see .github/workflows/build-history-
snapshot.yml, workflow_dispatch only) once a season's playoffs finish,
to roll that season into the frozen snapshot.

Usage: python scripts/build_history_snapshot.py
"""
from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import db
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season
from fantasy_football.metrics.pipeline import compute_and_store_lineup_efficiency, compute_and_store_season_metrics

OUT_PATH = Path(__file__).resolve().parent.parent / "history_snapshot" / "league_history.db"


def main() -> int:
    client = ESPNClient()
    current_season = client.credentials.current_season
    completed_seasons = list(range(2015, current_season))  # current_season itself is still live - never snapshotted
    print(f"Current season: {current_season}. Snapshotting completed seasons: {completed_seasons}")

    with tempfile.TemporaryDirectory() as tmp_dir:
        db.DB_PATH = Path(tmp_dir) / "league.db"
        conn = sqlite3.connect(db.DB_PATH)
        db.init_db(conn)

        for season in completed_seasons:
            print(f"Ingesting season {season}...")
            ingest_season(conn, client, season, log=print)
            compute_and_store_season_metrics(conn, season)
            compute_and_store_lineup_efficiency(conn, season)

        conn.execute("VACUUM")
        conn.commit()
        conn.close()

        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(db.DB_PATH, OUT_PATH)
        size_mb = OUT_PATH.stat().st_size / (1024 * 1024)
        print(f"\nWrote {OUT_PATH} ({size_mb:.1f} MB) covering seasons {completed_seasons[0]}-{completed_seasons[-1]}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
