#!/usr/bin/env python3
"""One-off diagnostic: user flagged that the projected bracket doesn't
look right because Nethercutt looks likely to lose his real week 14
matchup, yet the bye-race simulation still gives him real odds (24.8%).

This checks whether that's a real methodology gap: metrics.playoff_sim.
simulate_season/simulate_pf_race treat the CURRENT in-progress week's
matchup result as just another future random game (resampled from a
Normal distribution), NOT conditioned on the real, already-mostly-
decided live score - a documented "deliberate v1 simplification"
(see playoff_sim.py's remaining_matchups docstring). The current-week
live nudge (current_week_live_projection) only shifts the EXPECTED
SCORE slightly (15% weight) - it does not look at the actual matchup
scoreboard or who's already played.

Dumps Nethercutt's real week 14 matchup: both teams' live score,
projected final, and how many of each roster's players have already
played (a game clearly mostly over, despite being treated as a fresh
random draw in the sim).

Read-only - writes nothing, sends nothing.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football.espn_client import ESPNClient


def main() -> int:
    client = ESPNClient()
    season = client.credentials.current_season
    league = client.get_league(season)
    current_week = league.current_week

    print(f"Season {season}, week {current_week}")

    for bs in league.box_scores(current_week):
        if (bs.home_team and "Rising Sun" in bs.home_team.team_name) or (
            bs.away_team and "Rising Sun" in bs.away_team.team_name
        ):
            print(f"\n=== Nethercutt's matchup ===")
            print(f"  Home: {bs.home_team.team_name} score={bs.home_score} proj={bs.home_projected}")
            print(f"  Away: {bs.away_team.team_name} score={bs.away_score} proj={bs.away_projected}")

            for label, lineup in (("HOME", bs.home_lineup), ("AWAY", bs.away_lineup)):
                started = [p for p in lineup if p.slot_position not in ("BE", "IR")]
                finished = [p for p in started if p.game_played == 100]
                print(f"  {label} starters: {len(started)} total, {len(finished)} with game fully finished")
                for p in started:
                    print(
                        f"    {p.name} ({p.slot_position}): proj={p.projected_points:.1f} actual={p.points:.1f} "
                        f"game_played={p.game_played} on_bye={p.on_bye_week}"
                    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
