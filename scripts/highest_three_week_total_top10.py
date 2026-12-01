#!/usr/bin/env python3
"""One-off: top 10 highest 3-consecutive-week team totals, all-time,
with a twist on scripts/highest_three_week_total.py - no two windows
for the SAME team in the SAME season may share a week. A team can still
appear twice in the top 10, but only with fully disjoint week ranges
that season (greedy: keep the highest window, then skip any later,
lower window for that team-season that overlaps weeks with one already
kept). Also reports each row's final season standing (teams.final_standing).

Read-only - writes nothing, sends nothing.

Usage: python scripts/highest_three_week_total_top10.py
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import db
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season

SEASONS = list(range(2015, 2027))  # see ama.py's schema note: "Every view already spans ALL seasons (2015-present)"
WINDOW = 3
TOP_N = 10


def main() -> int:
    client = ESPNClient()
    current_season = client.credentials.current_season

    with tempfile.TemporaryDirectory() as tmp_dir:
        db.DB_PATH = Path(tmp_dir) / "league.db"
        conn = sqlite3.connect(db.DB_PATH)
        db.init_db(conn)

        for season in SEASONS:
            try:
                print(f"Ingesting season {season}...")
                ingest_season(conn, client, season, log=print)
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] season {season}: {exc}")

        # Live-patch the current week, same as highest_two/three_week_total.py.
        league = client.get_league(current_season)
        current_week = league.current_week
        box_scores = league.box_scores(current_week)
        team_pk_by_espn_id = dict(
            conn.execute(
                "SELECT espn_team_id, id FROM teams WHERE season_id = ?", (current_season,)
            ).fetchall()
        )
        live_patches = 0
        for bs in box_scores:
            for team, score in ((bs.home_team, bs.home_score), (bs.away_team, bs.away_score)):
                if team is None or score is None:
                    continue
                team_pk = team_pk_by_espn_id.get(team.team_id)
                if team_pk is None:
                    continue
                db.upsert(
                    conn, "weekly_team_scores",
                    {
                        "season_id": current_season, "week": current_week, "team_pk": team_pk,
                        "score": score, "completed": 1, "is_playoff": 0,
                    },
                    conflict_cols=["season_id", "week", "team_pk"],
                )
                live_patches += 1
        conn.commit()
        print(f"\nPatched {live_patches} live score(s) for season {current_season} week {current_week}")

        rows = conn.execute(
            """
            SELECT wts.season_id, wts.week, wts.team_pk, t.team_name, wts.score
            FROM weekly_team_scores wts
            JOIN teams t ON t.id = wts.team_pk
            WHERE wts.score IS NOT NULL
            ORDER BY wts.season_id, wts.team_pk, wts.week
            """
        ).fetchall()

        by_team_season: dict[tuple[int, int], dict[int, tuple[str, float]]] = {}
        for season_id, week, team_pk, team_name, score in rows:
            by_team_season.setdefault((season_id, team_pk), {})[week] = (team_name, score)

        windows = []
        for (season_id, team_pk), by_week in by_team_season.items():
            for start_week in by_week:
                span = [by_week.get(start_week + i) for i in range(WINDOW)]
                if any(s is None for s in span):
                    continue
                name = span[0][0]
                scores = [s[1] for s in span]
                windows.append((sum(scores), season_id, team_pk, name, start_week, scores))

        windows.sort(key=lambda w: w[0], reverse=True)

        def _result(season_id: int, week: int, team_pk: int) -> str:
            row = conn.execute(
                """
                SELECT home_team_pk, away_team_pk, home_score, away_score, completed
                FROM matchups
                WHERE season_id = ? AND week = ? AND (home_team_pk = ? OR away_team_pk = ?)
                """,
                (season_id, week, team_pk, team_pk),
            ).fetchone()
            if row is None:
                return "BYE"
            home_pk, away_pk, home_score, away_score, completed = row
            if home_score is None or away_score is None:
                return "in-progress" if not completed else "unknown"
            mine, theirs = (home_score, away_score) if team_pk == home_pk else (away_score, home_score)
            if mine > theirs:
                return "W"
            if mine < theirs:
                return "L"
            return "T"

        def _owner(team_pk: int) -> str:
            rows = conn.execute(
                """
                SELECT m.display_name, m.first_name, m.last_name
                FROM team_owners o JOIN managers m ON m.manager_id = o.manager_id
                WHERE o.team_pk = ?
                """,
                (team_pk,),
            ).fetchall()
            names = [r[0] or f"{r[1]} {r[2]}" for r in rows]
            return ", ".join(names) if names else "(unknown)"

        def _final_standing(season_id: int, team_pk: int) -> str:
            row = conn.execute(
                "SELECT final_standing FROM teams WHERE id = ?", (team_pk,)
            ).fetchone()
            if row is None or row[0] is None:
                return "unknown"
            return str(row[0])

        # Greedy dedupe: walk windows best-to-worst, keep a window unless it
        # shares a week with a window already kept for that same team+season.
        used_weeks: dict[tuple[int, int], set[int]] = {}
        top: list[tuple] = []
        for total, season_id, team_pk, name, start_week, scores in windows:
            key = (season_id, team_pk)
            span_weeks = set(range(start_week, start_week + WINDOW))
            if used_weeks.get(key, set()) & span_weeks:
                continue
            used_weeks.setdefault(key, set()).update(span_weeks)
            top.append((total, season_id, team_pk, name, start_week, scores))
            if len(top) >= TOP_N:
                break

        print(f"\n=== Top {TOP_N} highest {WINDOW}-consecutive-week totals, all-time (no overlapping weeks per team-season) ===")
        for total, season_id, team_pk, name, start_week, scores in top:
            results = [_result(season_id, start_week + i, team_pk) for i in range(WINDOW)]
            owner = _owner(team_pk)
            standing = _final_standing(season_id, team_pk)
            weeks_str = "-".join(str(start_week + i) for i in range(WINDOW))
            detail = " + ".join(f"{s:.2f} [{r}]" for s, r in zip(scores, results))
            print(
                f"  {total:.2f} - Season {season_id} Weeks {weeks_str}: {name} (owner={owner}) "
                f"(final_standing={standing}) ({detail})"
            )

    return 0


if __name__ == "__main__":
    sys.exit(main())
