"""One summary of the latest run, read straight from the database."""
import sqlite3


def _one(con, sql):
    return con.execute(sql).fetchone()[0]


def summary(con: sqlite3.Connection) -> dict:
    accounts = _one(con, "SELECT COUNT(*) FROM accounts")
    out = {
        "raw_rows": dict(con.execute("SELECT source, COUNT(*) FROM raw_records GROUP BY 1").fetchall()),
        "accounts": accounts,
        "accounts_discovered_from_leads": _one(con, "SELECT COUNT(*) FROM accounts WHERE on_target_list = 0"),
        "contacts": _one(con, "SELECT COUNT(*) FROM contacts"),
        "lead_rows_merged_into_contacts": _one(
            con, "SELECT COUNT(*) FROM raw_records WHERE source != 'target_list'") - _one(
            con, "SELECT COUNT(*) FROM contacts"),
        "contacts_without_account": _one(con, "SELECT COUNT(*) FROM contacts WHERE account_id IS NULL"),
        "enriched": _one(con, "SELECT COUNT(*) FROM enrichment WHERE wikidata_id IS NOT NULL"),
        "enrich_by_method": dict(con.execute("SELECT match_method, COUNT(*) FROM enrichment GROUP BY 1").fetchall()),
        "domains_missing": _one(con, "SELECT COUNT(*) FROM accounts WHERE domain IS NULL"),
        "tiers": dict(con.execute("SELECT final_tier, COUNT(*) FROM scores GROUP BY 1").fetchall()),
        "llm_status": dict(con.execute("SELECT llm_status, COUNT(*) FROM scores GROUP BY 1").fetchall()),
        "needs_review": _one(con, "SELECT COUNT(*) FROM scores WHERE needs_review = 1"),
        "queues": dict(con.execute("SELECT queue, COUNT(*) FROM routing GROUP BY 1").fetchall()),
        "last_sync": [dict(r) for r in con.execute(
            "SELECT object, sent, created, updated, failed, dry_run, run_at FROM sync_log "
            "WHERE run_at = (SELECT MAX(run_at) FROM sync_log)")],
    }
    if accounts:
        out["enrich_match_rate"] = round(out["enriched"] / accounts, 3)
    return out
