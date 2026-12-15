#!/usr/bin/env python3
"""One-off: posts the playoff bracket graphic + written analysis to
GroupMe. The chart image is committed at scratch/bracket_chart.png
(temporary - GitHub Actions has no access to the local sandbox that
generated it) purely so this run can read its bytes; delete that file
once this has posted successfully.

Falls back to a text-only post if GROUPME_ACCESS_TOKEN isn't configured
or the image upload fails for any reason - the user said they'd send
the image manually in that case.

Usage: python scripts/post_bracket_to_groupme.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import config
from fantasy_football.groupme_client import (
    send_long_message,
    send_message_with_image,
    to_groupme_text,
    upload_image,
)

IMAGE_PATH = Path(__file__).resolve().parent.parent / "scratch" / "bracket_chart.png"

CAPTION = "🏆 Playoffs are set! Bracket, odds, and this week's matchups below 👇"

ANALYSIS = """**Playoffs Are Locked — Bracket & Week 1 Analysis**

Final Regular Season Seeding: Klei (1, bye), Driscoll (2, bye), Hazard (3), Nethercutt (4), Bradford (5), Katz (6)

**This Week's Quarterfinals**

#3 Quinn Hazard (Snacks and Waddles Nursery) vs. #6 Matthew Katz (Love thy Nabers) — essentially a coin flip (Katz 52%, Hazard 48%). Katz had the weakest season profile of any playoff team, but his roster is playing better right now than his seed suggests.

#4 Austin Nethercutt (House of the Rising Sun God) vs. #5 Alex Bradford (Robbying Moore TDs) — Nethercutt is favored (61% to 39%), but it all hinges on Gibbs: he's questionable, and if he plays, Nethercutt's a strong favorite here. If he doesn't, this is basically a coin flip with Bradford — at that point we might as well pencil Ian in as the 4 seed.

**Narratives to Watch**

Matthew Katz is still chasing his first-ever ring. He's historically the league's best "no ring" case — the best career win% of anyone who's ever played in this league, 8 career playoff trips, and still nothing to show for it. A title this year changes that story completely.

Alex Bradford has never even reached a finals, let alone won one. He's the only one of the six playoff teams with zero career finals appearances. A real breakthrough run would mark his first serious claim to league relevance.

Klei, Driscoll, Hazard, and Nethercutt are all single-ring champions. Any of them winning a second title starts separating themselves from the pack and climbing toward the real pantheon — currently topped by Nick McGillivray's three rings, with Aaron Hendel the only other multi-time champion at two.

**Power Ranking & Championship Odds**

Driscoll tops the current power ranking (147.7) and is the overall championship favorite (31.1%) — ahead of #1 overall seed Klei (24.3%). Seeding locked the bracket shape, but it didn't lock in who's playing best right now.

**Last Place**

Ian Forrest (Doody Guac Boys) finishes dead last in the regular season. No punishment was formally agreed on this year — but a true British lad would make up for the Bachelor punishment he put Driscoll through himself, no vote needed.
"""


def main() -> int:
    bot_id = config.groupme_bot_id()
    if not bot_id:
        print("GROUPME_BOT_ID not set - cannot post.")
        return 1

    access_token = config.groupme_access_token()
    image_url = None
    if access_token and IMAGE_PATH.exists():
        try:
            image_bytes = IMAGE_PATH.read_bytes()
            image_url = upload_image(access_token, image_bytes)
            print(f"Uploaded image: {image_url}")
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] image upload failed, falling back to text-only: {exc}")
    elif not access_token:
        print("GROUPME_ACCESS_TOKEN not set - posting text-only.")
    elif not IMAGE_PATH.exists():
        print(f"[warn] {IMAGE_PATH} not found - posting text-only.")

    if image_url:
        send_message_with_image(bot_id, to_groupme_text(CAPTION), image_url)
        print("Posted image with caption.")
    else:
        send_long_message(bot_id, CAPTION)
        print("Posted caption only (no image) - send the chart manually.")

    send_long_message(bot_id, ANALYSIS)
    print("Posted full analysis.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
