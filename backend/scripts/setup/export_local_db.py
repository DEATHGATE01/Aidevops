#!/usr/bin/env python3
"""Export local VidhanAI SQLite DB to JSON for uploading to Render."""
import sqlite3, json, os, sys
from datetime import datetime

DB_PATH = "backend/instance/regulation_alert.db"
OUT_PATH = "backend/scripts/setup/db_export.json"

if not os.path.exists(DB_PATH):
    print(f"DB not found at {DB_PATH}")
    sys.exit(1)

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row

tables = ["bills", "bill_contents", "acts", "bill_act_links", "lifecycle_events",
          "bill_summaries", "bill_versions", "users", "search_analytics",
          "user_subscriptions", "user_favorites", "user_reading_history",
          "bill_notifications", "act_summaries", "statute_history", "bill_news_analyses"]

data = {}
for t in tables:
    try:
        rows = conn.execute(f"SELECT * FROM {t}").fetchall()
        data[t] = [dict(r) for r in rows]
        print(f"  {t}: {len(data[t])} rows")
    except Exception as e:
        print(f"  {t}: SKIPPED ({e})")

conn.close()

os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
with open(OUT_PATH, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, default=str)

print(f"\nExported to {OUT_PATH}")
print(f"Total tables: {len(data)}")
