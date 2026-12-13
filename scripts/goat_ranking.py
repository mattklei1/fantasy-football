#!/usr/bin/env python3
"""One-off: rank this league's all-time top managers (not team names -
see history_data.py's canonical-manager merging, which already collapses
a manager's history across team renames/relinks).

Methodology (a composite "GOAT score" - there's no single official
stat for this, so this combines the signals that matter most for an
all-time ranking, in order of weight):
  1. Championships (5 pts each) - the actual goal of the game.
  2. Finals appearances, non-championship (2 pts each) - got to the
     title game and didn't win; still a real deep-playoff accomplishment.
  3. Playoff appearances (1 pt each) - rewards sustained competitiveness
     over a career, not just one or two peak runs.
  4. Career win% across regular season + playoffs combined (up to 10 pts,
     scaled by win_pct) - the most direct skill signal.
  5. Career points-for percentile, era-normalized (up to 10 pts, scaled
     by the percentile) - rewards being a genuinely strong SCORING team
     relative to that year's league, not just benefiting from a weak
     bracket; using the percentile (not raw points) keeps 2015 and 2026
     comparable.
  6. Last-place finishes (-2 pts each) - an all-time great shouldn't have
     a lot of these.

Reuses fantasy_football.history_data.get_hall_of_fame() UNCHANGED (the
same real per-manager career stats the app's own History page shows) -
this script only adds the ranking weights on top.

Restores the committed, frozen full-history snapshot (history_snapshot/
league_history.db - see fantasy_football/history_snapshot.py) instead
of re-ingesting every season from ESPN, then live-ingests only the
current season on top - a single-season ESPN fetch instead of a
12-season one.

Usage: python scripts/goat_ranking.py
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


def main() -> int:
    client = ESPNClient()
    current_season = client.credentials.current_season

    with history_snapshot.restore() as db_path:
        db.DB_PATH = db_path
        conn = sqlite3.connect(db_path)

        print(f"Ingesting current season {current_season}...")
        ingest_season(conn, client, current_season, log=print)
        compute_and_store_season_metrics(conn, current_season)

        hof = history_data.get_hall_of_fame()
        if hof.empty:
            print("No hall-of-fame data available.")
            return 0

        hof["total_games"] = (
            hof["reg_wins"] + hof["reg_losses"] + hof["reg_ties"]
            + hof["playoff_wins"] + hof["playoff_losses"] + hof["playoff_ties"]
        )
        hof["total_wins"] = hof["reg_wins"] + hof["playoff_wins"]
        hof["total_ties"] = hof["reg_ties"] + hof["playoff_ties"]
        safe_games = hof["total_games"].replace(0, 1)  # 0 games -> 0 wins too, so 0/1 = 0.0, same result as skipping the divide
        hof["career_win_pct"] = (hof["total_wins"] + 0.5 * hof["total_ties"]) / safe_games
        hof["finals_non_champ"] = hof["finals_appearances"] - hof["championships"]

        # career_points_for_pct (each season's percentile-within-field,
        # averaged across a career) naturally regresses toward 0.5 for
        # most managers - a career average of a per-season percentile
        # behaves like a sample mean, so by the time 10-12 seasons are
        # averaged together nearly everyone lands in a tight 0.4-0.65
        # band even though the league's real scoring talent gap is much
        # wider (user feedback: "40 to 60 is too narrow"). Min-max
        # rescaling it across just this league's managers (worst -> 0,
        # best -> 1) stretches that real gap back out to use the FULL
        # weight range, rather than the raw percentile wasting most of
        # WEIGHT_POINTS_FOR_PCT's 10 points on a difference that never
        # actually spans more than ~0.35 either way.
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

        print(f"\n=== ALL-TIME GOAT RANKING (all {len(ranked)} managers) ===")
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
