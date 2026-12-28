"""Merge raw rows into one account per company and one contact per person.

Rows join the same account when they share
  1. a company domain (website or work email),
  2. the same name key ('Exxon Mobil Corp' == 'ExxonMobil'), or
  3. a near-identical name (fuzzy score >= FUZZY_THRESHOLD, names of 6+ letters,
     compared only within the same first letter to keep it fast at volume).
"""
import logging
import sqlite3
from collections import Counter, defaultdict

from rapidfuzz import fuzz

from .normalize import clean_domain, clean_email, clean_name, email_domain, name_key

log = logging.getLogger(__name__)
FUZZY_THRESHOLD = 92


class UnionFind:
    def __init__(self):
        self.parent: dict[int, int] = {}

    def find(self, x: int) -> int:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        self.parent[max(ra, rb)] = min(ra, rb)
        return True


def _record_domains(r) -> set[str]:
    domains = {clean_domain(r["website_raw"]), email_domain(clean_email(r["email"]))}
    return {d for d in domains if d}


def cluster(records: list) -> tuple[dict[int, int], dict[int, str]]:
    """Return raw_id -> cluster root, and raw_id -> rule that first linked it."""
    uf = UnionFind()
    rule: dict[int, str] = {}
    first_by_key: dict[tuple[str, str], int] = {}

    def link(rid: int, kind: str, value: str):
        key = (kind, value)
        if key in first_by_key:
            if uf.union(first_by_key[key], rid):
                rule.setdefault(rid, kind)
        else:
            first_by_key[key] = rid

    for r in records:
        rid = r["raw_id"]
        uf.find(rid)
        for d in _record_domains(r):
            link(rid, "domain", d)
        if nk := name_key(r["company_raw"]):
            link(rid, "name_key", nk)

    # Fuzzy pass across the distinct cleaned names that are still apart.
    names: dict[str, int] = {}
    for r in records:
        cn = clean_name(r["company_raw"])
        if len(cn.replace(" ", "")) >= 6:
            names.setdefault(cn, r["raw_id"])
    blocks: dict[str, list[str]] = defaultdict(list)
    for cn in names:
        blocks[cn[0]].append(cn)
    for block in blocks.values():
        for i, a in enumerate(block):
            for b in block[i + 1:]:
                if fuzz.token_sort_ratio(a, b) >= FUZZY_THRESHOLD and uf.union(names[a], names[b]):
                    rule.setdefault(max(names[a], names[b]), "fuzzy_name")

    roots = {r["raw_id"]: uf.find(r["raw_id"]) for r in records}
    for r in records:
        rule.setdefault(r["raw_id"], "seed")
    return roots, rule


def _pick_name(rows) -> str:
    target = [r["company_raw"].strip() for r in rows if r["source"] == "target_list" and r["company_raw"]]
    if target:
        return target[0]
    variants = Counter(r["company_raw"].strip() for r in rows if r["company_raw"] and r["company_raw"].strip())
    # Prefer mixed-case spellings over ALL CAPS or all lowercase, then the most common.
    ranked = sorted(variants.items(), key=lambda kv: (kv[0].isupper() or kv[0].islower(), -kv[1], len(kv[0])))
    return ranked[0][0] if ranked else "Unknown"


def _pick_domain(rows) -> str:
    sites = Counter(d for r in rows if (d := clean_domain(r["website_raw"])))
    if sites:
        return sites.most_common(1)[0][0]
    mails = Counter(d for r in rows if (d := email_domain(clean_email(r["email"]))))
    return mails.most_common(1)[0][0] if mails else ""


def run(con: sqlite3.Connection) -> dict:
    records = [dict(r) for r in con.execute("SELECT * FROM raw_records ORDER BY raw_id")]
    with_company = [r for r in records if (r["company_raw"] or "").strip() or _record_domains(r)]
    roots, rule = cluster(with_company)

    groups: dict[int, list] = defaultdict(list)
    for r in with_company:
        groups[roots[r["raw_id"]]].append(r)

    for table in ("routing", "scores", "enrichment", "contacts", "account_records", "accounts"):
        con.execute(f"DELETE FROM {table}")

    raw_to_account: dict[int, int] = {}
    for rows in groups.values():
        name, domain = _pick_name(rows), _pick_domain(rows)
        key = domain or "name:" + name_key(name)
        cur = con.execute(
            "INSERT INTO accounts (account_key, name, domain, on_target_list, record_count) VALUES (?,?,?,?,?)",
            (key, name, domain or None, int(any(r["source"] == "target_list" for r in rows)), len(rows)),
        )
        for r in rows:
            raw_to_account[r["raw_id"]] = cur.lastrowid
            con.execute("INSERT INTO account_records VALUES (?,?,?)", (cur.lastrowid, r["raw_id"], rule[r["raw_id"]]))

    # Contacts: one per email address.
    people: dict[str, list] = defaultdict(list)
    invalid_emails = 0
    for r in records:
        if r["source"] == "target_list":
            continue
        email = clean_email(r["email"])
        if email:
            people[email].append(r)
        else:
            invalid_emails += 1
    for email, rows in people.items():
        rows.sort(key=lambda r: (r["submitted_at"] or "", r["raw_id"]))
        latest = rows[-1]
        msgs = [r["message"] for r in rows if r["message"]]
        con.execute(
            """INSERT INTO contacts (email, first_name, last_name, title, account_id, sources, touches,
               latest_message, simulated) VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                email, latest["first_name"], latest["last_name"],
                next((r["title"] for r in reversed(rows) if r["title"]), None),
                raw_to_account.get(latest["raw_id"]), ",".join(sorted({r["source"] for r in rows})),
                len(rows), msgs[-1] if msgs else None, int(any(r["simulated"] for r in rows)),
            ),
        )
    con.commit()

    lead_rows = sum(1 for r in records if r["source"] != "target_list")
    stats = {
        "raw_rows": len(records),
        "accounts": len(groups),
        "account_rows_merged": len(with_company) - len(groups),
        "accounts_discovered": con.execute("SELECT COUNT(*) FROM accounts WHERE on_target_list = 0").fetchone()[0],
        "lead_rows": lead_rows,
        "contacts": len(people),
        "duplicate_lead_rows_removed": lead_rows - invalid_emails - len(people),
        "invalid_emails": invalid_emails,
        "match_rules": dict(Counter(rule.values())),
    }
    log.info("dedupe %s", stats)
    return stats
