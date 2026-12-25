#!/usr/bin/env python3
"""One-off: current-week playoff matchups with live score, ESPN projection,
win probability (live-remaining-stdev model, same as the Matchups page) and
per-player projections + injury status. Usage: python scripts/dump_semis_preview.py"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football.dashboard_data import _live_remaining_stdev
from fantasy_football.espn_client import ESPNClient
from fantasy_football.metrics.win_probability import TeamProjection, win_probability


def main() -> int:
    client = ESPNClient()
    league = client.get_league(client.credentials.current_season)
    wk = league.current_week
    reg = league.settings.reg_season_count
    stdev = {t.team_id: statistics.stdev([s for s in t.scores[:reg] if s]) for t in league.teams}
    out = {"week": wk, "matchups": []}
    for bs in league.box_scores(wk):
        if bs.home_team is None or bs.away_team is None:
            continue
        sides = {}
        for side in ("home", "away"):
            team = getattr(bs, f"{side}_team")
            score, proj = getattr(bs, f"{side}_score"), getattr(bs, f"{side}_projected")
            sides[side] = {
                "team": team.team_name, "id": team.team_id, "score": score, "proj": proj,
                "full_stdev": stdev[team.team_id],
                "lineup": [
                    {"name": p.name, "slot": p.slot_position, "pos": p.position, "pro_team": p.proTeam,
                     "points": p.points, "proj": p.projected_points, "injury": getattr(p, "injuryStatus", None),
                     "game_date": str(getattr(p, "game_date", None))}
                    for p in getattr(bs, f"{side}_lineup")
                ],
            }
        h, a = sides["home"], sides["away"]
        ph = win_probability(
            TeamProjection(h["id"], h["proj"], _live_remaining_stdev(h["full_stdev"], h["proj"], h["score"])),
            TeamProjection(a["id"], a["proj"], _live_remaining_stdev(a["full_stdev"], a["proj"], a["score"])),
        )
        out["matchups"].append({"home": h, "away": a, "home_win_prob": ph})
    print("JSON_START")
    print(json.dumps(out))
    print("JSON_END")
    return 0


if __name__ == "__main__":
    sys.exit(main())
