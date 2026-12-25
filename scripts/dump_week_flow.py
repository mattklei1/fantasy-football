#!/usr/bin/env python3
"""One-off: dump a playoff week's fantasy box scores + the NFL game
play-by-play for every game involving a rostered starter, for a
game-flow x matchup-flow recap. Usage: python scripts/dump_week_flow.py [week]"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football.espn_client import ESPNClient

SITE = "https://site.api.espn.com/apis/site/v2/sports/football/nfl"


def get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def main() -> int:
    client = ESPNClient()
    season = client.credentials.current_season
    league = client.get_league(season)
    week = int(sys.argv[1]) if len(sys.argv) > 1 else league.current_week - 1
    out = {"week": week, "matchups": [], "games": {}}
    teams_in_play = set()
    for bs in league.box_scores(week):
        m = {}
        for side in ("home", "away"):
            team = getattr(bs, f"{side}_team")
            lineup = getattr(bs, f"{side}_lineup")
            m[side] = {
                "team": getattr(team, "team_name", str(team)),
                "score": getattr(bs, f"{side}_score"),
                "lineup": [
                    {
                        "name": p.name, "slot": p.slot_position, "pos": p.position, "pro_team": p.proTeam,
                        "points": p.points, "projected": getattr(p, "projected_points", None),
                        "game_date": str(getattr(p, "game_date", None)),
                    }
                    for p in lineup
                ],
            }
            if m[side]["team"] in ("Robbying Moore TDs", "House of the Rising Sun God"):
                teams_in_play |= {p.proTeam for p in lineup if p.slot_position not in ("BE", "IR")}
        out["matchups"].append(m)
    out["teams_in_play"] = sorted(teams_in_play)
    nxt = []
    for bs in league.box_scores(league.current_week):
        row = {}
        for side in ("home", "away"):
            team = getattr(bs, f"{side}_team")
            lineup = getattr(bs, f"{side}_lineup")
            row[side] = {
                "team": getattr(team, "team_name", str(team)) if team else None,
                "score": getattr(bs, f"{side}_score"),
                "proj": sum((p.projected_points or 0) for p in lineup if p.slot_position not in ("BE", "IR")),
            }
        nxt.append(row)
    out["current_week"] = league.current_week
    out["current_matchups"] = nxt
    out["standings"] = [(t.team_name, t.wins, t.losses, t.points_for, t.standing) for t in league.standings()]

    # regular season week -> ESPN scoreboard week number (regular season type 2)
    sb = get(f"{SITE}/scoreboard?seasontype=2&week={week}")
    for ev in sb.get("events", []):
        comp = ev["competitions"][0]
        abbrs = [c["team"]["abbreviation"] for c in comp["competitors"]]
        info = {"id": ev["id"], "date": ev["date"], "name": ev["shortName"], "abbrs": abbrs,
                "status": ev["status"]["type"]["description"]}
        out["games"][ev["id"]] = info
    # play-by-play for each game touching Bradford/Nethercutt starters
    for gid, info in out["games"].items():
        if not set(info["abbrs"]) & {t.replace("WSH", "WSH") for t in teams_in_play}:
            continue
        s = get(f"{SITE}/summary?event={gid}")
        plays = []
        for drive in s.get("drives", {}).get("previous", []):
            for p in drive.get("plays", []):
                plays.append({
                    "q": p.get("period", {}).get("number"), "clock": p.get("clock", {}).get("displayValue"),
                    "type": p.get("type", {}).get("text"), "text": p.get("text"),
                    "scoring": p.get("scoringPlay"), "away": p.get("awayScore"), "home": p.get("homeScore"),
                    "wallclock": p.get("wallclock"),
                })
        info["plays"] = plays
        info["boxscore_teams"] = [t["team"]["abbreviation"] for t in s.get("boxscore", {}).get("teams", [])]
    print("JSON_START")
    print(json.dumps(out))
    print("JSON_END")
    return 0


if __name__ == "__main__":
    sys.exit(main())
