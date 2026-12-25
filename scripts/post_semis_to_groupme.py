#!/usr/bin/env python3
"""One-off: posts the round 1 recap + semifinal look-ahead graphics to
GroupMe with a short Christmas intro. The PNGs are committed under
scratch/ temporarily (Actions can't see the local sandbox) - delete them
after a successful post.

Usage: python scripts/post_semis_to_groupme.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import config
from fantasy_football.groupme_client import send_message, send_message_with_image, to_groupme_text, upload_image

SCRATCH = Path(__file__).resolve().parent.parent / "scratch"

RECAP_TEXT = """🎄 Merry Christmas, Pike League! Round 1 recap + semifinal look ahead below.

**Round 1:** Nethercutt edged Bradford 132.9 to 131.2 on Sunday Night Football. Bradford led by 8.3 going in, there were 5 lead changes (4 in the final 2:04), and a late Cousins INT flipped it for good. Katz rolled Hazard 159.0 to 110.9.

Klei and Driscoll were in Hawaii on bye 🌴"""

LOOK_TEXT = """👀 **Semifinal look ahead** (as of Christmas): Nethercutt 56% over Klei, Driscoll 52% over Katz. Key players and injuries to watch are in the graphic. Nethercutt (Gibbs) and Katz (Nabers + Likely) have the last word on Monday night."""


def main() -> int:
    bot_id = config.groupme_bot_id()
    token = config.groupme_access_token()
    if not bot_id or not token:
        print("Missing GROUPME_BOT_ID or GROUPME_ACCESS_TOKEN - nothing posted.")
        return 1
    for text, name in ((RECAP_TEXT, "playoff_recap_w15.png"), (LOOK_TEXT, "semis_lookahead_w16.png")):
        url = upload_image(token, (SCRATCH / name).read_bytes())
        print(f"Uploaded {name}: {url}")
        send_message_with_image(bot_id, to_groupme_text(text), url)
        print(f"Posted {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
