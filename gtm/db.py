"""SQLite schema. Each pipeline stage reads the previous stage's table and
rewrites its own, so any stage can be rerun on its own."""
import sqlite3
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_records (
    raw_id       INTEGER PRIMARY KEY,
    source       TEXT NOT NULL,          -- target_list | event_scan | inbound_form
    company_raw  TEXT,
    website_raw  TEXT,
    first_name   TEXT,
    last_name    TEXT,
    email        TEXT,
    title        TEXT,
    message      TEXT,
    event        TEXT,
    submitted_at TEXT,
    simulated    INTEGER NOT NULL DEFAULT 0
);

-- One golden row per real-world company.
CREATE TABLE IF NOT EXISTS accounts (
    account_id   INTEGER PRIMARY KEY,
    account_key  TEXT NOT NULL UNIQUE,   -- stable key, also the HubSpot upsert key
    name         TEXT NOT NULL,
    domain       TEXT,
    on_target_list INTEGER NOT NULL,
    record_count INTEGER NOT NULL
);

-- Lineage: which raw rows were merged into which account.
CREATE TABLE IF NOT EXISTS account_records (
    account_id INTEGER NOT NULL REFERENCES accounts(account_id),
    raw_id     INTEGER NOT NULL REFERENCES raw_records(raw_id),
    match_rule TEXT NOT NULL,            -- domain | name_key | fuzzy_name | seed
    PRIMARY KEY (account_id, raw_id)
);

CREATE TABLE IF NOT EXISTS contacts (
    contact_id INTEGER PRIMARY KEY,
    email      TEXT NOT NULL UNIQUE,     -- lowercased
    first_name TEXT,
    last_name  TEXT,
    title      TEXT,
    account_id INTEGER REFERENCES accounts(account_id),
    sources    TEXT NOT NULL,            -- e.g. "event_scan,inbound_form"
    touches    INTEGER NOT NULL,
    latest_message TEXT,
    simulated  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS enrichment_cache (
    cache_key  TEXT PRIMARY KEY,
    response   TEXT NOT NULL,
    fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS enrichment (
    account_id   INTEGER PRIMARY KEY REFERENCES accounts(account_id),
    wikidata_id  TEXT,
    match_method TEXT NOT NULL,          -- domain | name | none
    industry     TEXT,
    employees    INTEGER,
    revenue_usd  REAL,
    country      TEXT,
    website      TEXT,
    description  TEXT
);

CREATE TABLE IF NOT EXISTS scores (
    account_id    INTEGER PRIMARY KEY REFERENCES accounts(account_id),
    rules_score   INTEGER NOT NULL,
    rules_tier    TEXT NOT NULL,
    llm_tier      TEXT,
    llm_score     INTEGER,
    use_cases     TEXT,
    rationale     TEXT,
    confidence    TEXT,
    needs_review  INTEGER NOT NULL,
    llm_attempts  INTEGER NOT NULL,
    llm_status    TEXT NOT NULL,         -- ok | repaired | fallback | skipped
    final_tier    TEXT NOT NULL,
    model         TEXT
);

CREATE TABLE IF NOT EXISTS routing (
    account_id INTEGER PRIMARY KEY REFERENCES accounts(account_id),
    queue      TEXT NOT NULL,
    next_step  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_log (
    run_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    object   TEXT NOT NULL,
    sent     INTEGER NOT NULL,
    created  INTEGER NOT NULL,
    updated  INTEGER NOT NULL,
    failed   INTEGER NOT NULL,
    dry_run  INTEGER NOT NULL
);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return con
