"""Loader for the committed, frozen full-history snapshot (history_
snapshot/league_history.db - built by scripts/build_history_snapshot.py)
covering every season through the last one that's fully finished.

One-off analysis scripts (scripts/highest_*, grade_*, goat_ranking,
playoff_picture, etc.) used to call ingest_season() for EVERY season
2015-present, on every single run, just to answer one question - slow
and wasteful, since every season before the current one is permanently
frozen (it never changes again once its playoffs finish). This module
restores that frozen portion from the committed snapshot in ~1 second
instead of re-fetching it from ESPN, so a script only needs to live-
ingest the CURRENT season on top.

Usage (replaces the old "ingest every season in SEASONS" loop):

    from fantasy_football import db, history_snapshot
    from fantasy_football.espn_client import ESPNClient
    from fantasy_football.ingest import ingest_season
    from fantasy_football.metrics.pipeline import compute_and_store_season_metrics

    client = ESPNClient()
    current_season = client.credentials.current_season
    with history_snapshot.restore() as db_path:
        db.DB_PATH = db_path
        conn = sqlite3.connect(db_path)
        ingest_season(conn, client, current_season, log=print)  # only ONE season hits ESPN
        compute_and_store_season_metrics(conn, current_season)
        ...  # query away - every prior season's data is already in conn

If the snapshot file doesn't exist yet (e.g. a fresh checkout before
scripts/build_history_snapshot.py has ever been run), restore() falls
back to an empty DB and logs a warning - callers that need full history
in that case should ingest it themselves the old way, or run
build_history_snapshot.py first.
"""
from __future__ import annotations

import contextlib
import shutil
import sqlite3
import tempfile
from pathlib import Path

from . import db

SNAPSHOT_PATH = Path(__file__).resolve().parent.parent / "history_snapshot" / "league_history.db"


def snapshot_seasons() -> tuple[int, int] | None:
    """(first_season, last_season) covered by the committed snapshot, or
    None if no snapshot has been built yet."""
    if not SNAPSHOT_PATH.exists():
        return None
    conn = sqlite3.connect(SNAPSHOT_PATH)
    try:
        row = conn.execute("SELECT MIN(season_id), MAX(season_id) FROM seasons").fetchone()
    finally:
        conn.close()
    return (row[0], row[1]) if row and row[0] is not None else None


@contextlib.contextmanager
def restore():
    """Copies the committed snapshot into a fresh temp directory (owned
    and cleaned up by this context manager) and yields its DB path,
    ready to open and ingest the current season on top of. Yields a
    path to a fresh empty (but schema-initialized) DB if no snapshot
    exists yet."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        target = Path(tmp_dir) / "league.db"
        if SNAPSHOT_PATH.exists():
            shutil.copy(SNAPSHOT_PATH, target)
        else:
            print(
                f"[warn] no history snapshot found at {SNAPSHOT_PATH} - starting from an empty DB. "
                "Run scripts/build_history_snapshot.py first for fast full-history queries."
            )
            conn = sqlite3.connect(target)
            db.init_db(conn)
            conn.close()
        yield target
