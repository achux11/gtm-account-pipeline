"""Load the three lead sources into raw_records, unchanged."""
import csv
import logging
import sqlite3
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

SOURCES = {
    "target_list": "target_accounts.csv",
    "event_scan": "event_contacts.csv",
    "inbound_form": "inbound_forms.csv",
}


def _rows(path: Path):
    with open(path, newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


def run(con: sqlite3.Connection, raw_dir: Path | None = None) -> dict:
    raw_dir = Path(raw_dir or config.RAW_DIR)
    # Clear downstream tables first (they reference raw_records); the enrichment cache is kept.
    for table in ("routing", "scores", "enrichment", "contacts", "account_records", "accounts", "raw_records"):
        con.execute(f"DELETE FROM {table}")
    counts = {}
    for source, filename in SOURCES.items():
        n = 0
        for r in _rows(raw_dir / filename):
            con.execute(
                """INSERT INTO raw_records (source, company_raw, website_raw, first_name, last_name, email,
                   title, message, event, submitted_at, simulated) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    source, r.get("company_name") or r.get("company"), r.get("website"),
                    r.get("first_name"), r.get("last_name"), r.get("email"), r.get("title"),
                    r.get("message"), r.get("event"), r.get("submitted_at"),
                    1 if (r.get("simulated") or "").lower() == "true" else 0,
                ),
            )
            n += 1
        counts[source] = n
    con.commit()
    log.info("ingested %s", counts)
    return counts
