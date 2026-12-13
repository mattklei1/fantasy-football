#!/usr/bin/env python3
"""Second analysis, companion to scripts/goat_ranking.py: the same GOAT
composite ranking, but scoped to just the past 6 seasons (the current
season plus the 5 before it) instead of the league's full 2015-present
history - a "who's been best recently" view rather than "who's been
best ever."

Same methodology/weights as goat_ranking.py (see that script's
docstring for the full reasoning) - the only difference is passing
`seasons=` to history_data.get_hall_of_fame() to restrict every
underlying query to this window.

Usage: python scripts/goat_ranking_recent.py
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import db, history_data, history_snapshot
from fantasy_football.espn_client import ESPNClient
from fantasy_football.ingest import ingest_season
from fantasy_football.metrics.pipeline import compute_and_store_season_metrics

WEIGHT_CHAMPIONSHIP = 5
WEIGHT_FINALS_NON_CHAMP = 2
WEIGHT_PLAYOFF_APPEARANCE = 1
WEIGHT_WIN_PCT = 10
WEIGHT_POINTS_FOR_PCT = 10
WEIGHT_LAST_PLACE = -2
YEARS_BACK = 6


def main() -> int:
    client = ESPNClient()
    current_season = client.credentials.current_season
    seasons = list(range(current_season - YEARS_BACK + 1, current_season + 1))
    print(f"Scoping to the last {YEARS_BACK} seasons: {seasons}")

    with history_snapshot.restore() as db_path:
        db.DB_PATH = db_path
        conn = sqlite3.connect(db_path)

        print(f"Ingesting current season {current_season}...")
        ingest_season(conn, client, current_season, log=print)
        compute_and_store_season_metrics(conn, current_season)

        hof = history_data.get_hall_of_fame(seasons=seasons)
        if hof.empty:
            print("No hall-of-fame data available.")
            return 0

        hof["total_games"] = (
            hof["reg_wins"] + hof["reg_losses"] + hof["reg_ties"]
            + hof["playoff_wins"] + hof["playoff_losses"] + hof["playoff_ties"]
        )
        hof["total_wins"] = hof["reg_wins"] + hof["playoff_wins"]
        hof["total_ties"] = hof["reg_ties"] + hof["playoff_ties"]
        safe_games = hof["total_games"].replace(0, 1)
        hof["career_win_pct"] = (hof["total_wins"] + 0.5 * hof["total_ties"]) / safe_games
        hof["finals_non_champ"] = hof["finals_appearances"] - hof["championships"]

        pf_pct_min = hof["career_points_for_pct"].min()
        pf_pct_max = hof["career_points_for_pct"].max()
        hof["pf_pct_rescaled"] = (hof["career_points_for_pct"] - pf_pct_min) / (pf_pct_max - pf_pct_min)

        hof["goat_score"] = (
            WEIGHT_CHAMPIONSHIP * hof["championships"]
            + WEIGHT_FINALS_NON_CHAMP * hof["finals_non_champ"]
            + WEIGHT_PLAYOFF_APPEARANCE * hof["playoff_appearances"]
            + WEIGHT_WIN_PCT * hof["career_win_pct"]
            + WEIGHT_POINTS_FOR_PCT * hof["pf_pct_rescaled"]
            + WEIGHT_LAST_PLACE * hof["last_place_finishes"]
        )

        ranked = hof.sort_values("goat_score", ascending=False).reset_index(drop=True)

        print(f"\n=== LAST {YEARS_BACK}-SEASON GOAT RANKING (all {len(ranked)} managers) ===")
        for i, r in ranked.iterrows():
            print(
                f"  #{i+1} {r.manager_name}: score={r.goat_score:.2f} | "
                f"championships={r.championships} ({r.championship_years}) | "
                f"finals={r.finals_appearances} | playoff_apps={r.playoff_appearances} | "
                f"career_record={r.total_wins}-{r.reg_losses + r.playoff_losses}-{r.total_ties} "
                f"(win%={r.career_win_pct*100:.1f}%) | "
                f"PF_pct={r.career_points_for_pct*100:.1f}% (rescaled={r.pf_pct_rescaled*100:.1f}%) | "
                f"last_place={r.last_place_finishes} | seasons={r.seasons_played}"
            )

    return 0


if __name__ == "__main__":
    sys.exit(main())
