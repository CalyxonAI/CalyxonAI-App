#!/usr/bin/env python3
"""
Small helper to inspect events.json and see what kinds of events
we are extracting (funding / partnership / expansion, etc.).
"""

import json
from pathlib import Path
from collections import Counter

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "Data"
EVENTS_PATH = DATA_DIR / "events.json"


def main():
    if not EVENTS_PATH.exists():
        print(f"events.json not found at {EVENTS_PATH}")
        return

    with EVENTS_PATH.open("r", encoding="utf-8") as f:
        events = json.load(f)

    if not isinstance(events, list):
        print("events.json is expected to be a JSON array (list).")
        return

    # 1) Count by event_type
    types = [e.get("event_type") or "unknown" for e in events]
    print("Event counts by type:")
    for t, c in Counter(types).most_common():
        print(f"  {t}: {c}")
    print()

    # 2) Show a couple of examples per type
    for event_type in sorted(set(types)):
        print(f"=== Examples for event_type='{event_type}' ===")
        count = 0
        for e in events:
            if (e.get("event_type") or "unknown") != event_type:
                continue
            raw = e.get("raw") or {}
            print("- title:", raw.get("title"))
            print("  source:", e.get("source_name"))
            print("  project_name:", e.get("project_name"))
            if event_type == "funding":
                print("  amount_raised_usd:", e.get("amount_raised_usd"))
            if event_type == "partnership":
                print("  partner_name:", e.get("partner_name"))
            if event_type == "expansion":
                print("  expansion_target:", e.get("expansion_target"))
            print()
            count += 1
            if count >= 2:
                break


if __name__ == "__main__":
    main()

