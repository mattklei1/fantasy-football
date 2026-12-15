#!/usr/bin/env python3
"""One-off: verifies GROUPME_ACCESS_TOKEN works end-to-end (upload +
attach) by posting a test image to the PRIVATE commissioner-only bot
(groupme_personal_bot_id), not the real league group - avoids spamming
the league with a duplicate of the already-posted bracket analysis.

The test image is committed temporarily at scratch/bracket_chart.png
(same reason as scripts/post_bracket_to_groupme.py - GitHub Actions has
no access to the local sandbox that renders charts); delete it again
once this confirms the upload path works.

Usage: python scripts/test_groupme_image.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fantasy_football import config
from fantasy_football.groupme_client import send_message_with_image, upload_image

IMAGE_PATH = Path(__file__).resolve().parent.parent / "scratch" / "bracket_chart.png"


def main() -> int:
    bot_id = config.groupme_personal_bot_id()
    if not bot_id:
        print("GROUPME_PERSONAL_BOT_ID not set - cannot run a private test post.")
        return 1

    access_token = config.groupme_access_token()
    if not access_token:
        print("GROUPME_ACCESS_TOKEN still not set.")
        return 1

    if not IMAGE_PATH.exists():
        print(f"{IMAGE_PATH} not found.")
        return 1

    image_bytes = IMAGE_PATH.read_bytes()
    image_url = upload_image(access_token, image_bytes)
    print(f"Uploaded image: {image_url}")

    send_message_with_image(bot_id, "Test: GROUPME_ACCESS_TOKEN image upload is working.", image_url)
    print("Posted to the private commissioner bot.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
