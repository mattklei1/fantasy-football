#!/usr/bin/env python3
"""One-off: dump the current + prior scoring period's waiver claims
(winners and losing bids) as JSON between markers in the job log."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football.espn_client import ESPNClient
from fantasy_football.waiver_report import fetch_week_claims


def main() -> int:
    client = ESPNClient()
    league = client.get_league(client.credentials.current_season)
    out = {"current_week": league.current_week, "budget": league.settings.acquisition_budget, "weeks": {}}
    for wk in (league.current_week, league.current_week - 1):
        claims = fetch_week_claims(league, scoring_period=wk)
        ids = [c.player_id for c in claims]
        info = {}
        if ids:
            ps = league.player_info(playerId=ids)
            ps = ps if isinstance(ps, list) else [ps]
            info = {p.playerId: p for p in ps if p}
        out["weeks"][wk] = [
            {
                "player": c.player_name,
                "position": getattr(info.get(c.player_id), "position", None),
                "nfl_team": getattr(info.get(c.player_id), "proTeam", None),
                "winner": c.winner_team,
                "winning_bid": c.winning_bid,
                "bids": [{"team": t, "bid": b, "status": s} for t, b, s in c.all_bids],
            }
            for c in claims
        ]
    print("JSON_START")
    print(json.dumps(out))
    print("JSON_END")
    return 0


if __name__ == "__main__":
    sys.exit(main())
