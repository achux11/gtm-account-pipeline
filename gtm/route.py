"""Assign each account to a queue with a clear next step."""
import logging
import sqlite3

log = logging.getLogger(__name__)


def decide(tier: str, country: str | None, needs_review: bool) -> tuple[str, str]:
    if needs_review:
        return "RevOps review", "Check the enrichment and score before routing"
    if tier == "A":
        return "Founders", "Founder outreach within 24 hours, with the meeting brief"
    if tier == "B":
        queue = "AE - North America" if country in ("United States", "United States of America", "Canada") \
            else "AE - International"
        return queue, "Add contacts to the outbound sequence"
    return "Marketing nurture", "Add to the monthly newsletter; no sales outreach"


def run(con: sqlite3.Connection) -> dict:
    con.execute("DELETE FROM routing")
    rows = con.execute("""SELECT s.account_id, s.final_tier, s.needs_review, e.country
                          FROM scores s LEFT JOIN enrichment e USING (account_id)""").fetchall()
    for r in rows:
        queue, step = decide(r["final_tier"], r["country"], bool(r["needs_review"]))
        con.execute("INSERT INTO routing VALUES (?,?,?)", (r["account_id"], queue, step))
    con.commit()
    stats = dict(con.execute("SELECT queue, COUNT(*) FROM routing GROUP BY 1 ORDER BY 2 DESC").fetchall())
    log.info("route %s", stats)
    return stats
