"""Enrich each account with firmographics from Wikidata (free, no API key).

For each account: search Wikidata by name, fetch the top candidates, keep the
one that looks like a company, and prefer the candidate whose official website
matches the account's domain. Every API response is cached in SQLite, so a
rerun makes no new calls. Calls are throttled to a minimum gap, and a 429 or
5xx pauses every caller (honouring Retry-After) before retrying with backoff.
"""
import asyncio
import json
import logging
import sqlite3
import time

import httpx
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential

from . import config
from .normalize import clean_domain, clean_name

log = logging.getLogger(__name__)

# Rough conversion to USD for scoring only (revenue is used as a size band).
FX_TO_USD = {"Q4917": 1.0, "Q4916": 1.08, "Q25224": 1.27, "Q25344": 1.12, "Q8146": 0.0067, "Q1104069": 0.73}
COMPANY_PROPS = ("P452", "P1128", "P2139", "P856")  # industry, employees, revenue, website


class RetryableError(Exception):
    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg)
        self.retry_after = retry_after


def _wait(retry_state) -> float:
    exc = retry_state.outcome.exception()
    if isinstance(exc, RetryableError) and exc.retry_after:
        return min(exc.retry_after, 60)
    return wait_exponential(multiplier=2, min=2, max=60)(retry_state)


class WikidataClient:
    def __init__(self, con: sqlite3.Connection, http: httpx.AsyncClient, concurrency: int):
        self.con, self.http = con, http
        self.sem = asyncio.Semaphore(concurrency)
        self.api_calls = 0
        self.cache_hits = 0
        self.retries = 0
        self.throttled = 0
        self._gate = asyncio.Lock()
        self._next_call = 0.0

    async def _wait_turn(self) -> None:
        """Space calls out by ENRICH_MIN_INTERVAL; a 429 pushes the next slot back for everyone."""
        async with self._gate:
            delay = self._next_call - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next_call = time.monotonic() + config.ENRICH_MIN_INTERVAL

    def _back_off(self, seconds: float) -> None:
        self.throttled += 1
        self._next_call = max(self._next_call, time.monotonic() + seconds)

    def _cached(self, key: str):
        row = self.con.execute("SELECT response FROM enrichment_cache WHERE cache_key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    async def get(self, key: str, params: dict) -> dict:
        if (hit := self._cached(key)) is not None:
            self.cache_hits += 1
            return hit
        params = {**params, "format": "json"}
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(6), wait=_wait, reraise=True,
            retry=retry_if_exception(lambda e: isinstance(e, (RetryableError, httpx.TransportError))),
        ):
            with attempt:
                if attempt.retry_state.attempt_number > 1:
                    self.retries += 1
                async with self.sem:
                    await self._wait_turn()
                    self.api_calls += 1
                    resp = await self.http.get(config.WIKIDATA_API, params=params)
                if resp.status_code == 429 or resp.status_code >= 500:
                    ra = resp.headers.get("Retry-After")
                    wait = float(ra) if ra and ra.isdigit() else 10.0
                    self._back_off(wait)
                    raise RetryableError(f"HTTP {resp.status_code}", wait)
                resp.raise_for_status()
                data = resp.json()
                if "error" in data:
                    raise RetryableError(f"API error {data['error'].get('code')}", 10.0)
        self.con.execute("INSERT OR REPLACE INTO enrichment_cache (cache_key, response) VALUES (?,?)",
                         (key, json.dumps(data)))
        self.con.commit()
        return data

    async def search(self, name: str, limit: int = 10) -> list[str]:
        data = await self.get(f"search{limit}:{name.lower()}", {
            "action": "wbsearchentities", "search": name, "language": "en", "type": "item", "limit": str(limit)})
        return [s["id"] for s in data.get("search", [])]

    async def entities(self, ids: list[str], props: str = "claims|labels|descriptions") -> dict:
        if not ids:
            return {}
        ids = sorted(set(ids))
        out = {}
        for i in range(0, len(ids), 50):  # API limit: 50 ids per call
            chunk = ids[i:i + 50]
            data = await self.get(f"entities:{props}:{'|'.join(chunk)}", {
                "action": "wbgetentities", "ids": "|".join(chunk), "props": props, "languages": "en"})
            out.update(data.get("entities", {}))
        return out


# ---- claim parsing -------------------------------------------------------------------

def _claims(entity: dict, prop: str) -> list[dict]:
    claims = [c for c in entity.get("claims", {}).get(prop, []) if c.get("rank") != "deprecated"]
    preferred = [c for c in claims if c.get("rank") == "preferred"]
    return preferred or claims


def _point_in_time(claim: dict) -> str:
    q = claim.get("qualifiers", {}).get("P585", [])
    return q[0].get("datavalue", {}).get("value", {}).get("time", "") if q else ""


def _latest_quantity(entity: dict, prop: str) -> tuple[float, str] | None:
    claims = [c for c in _claims(entity, prop) if c["mainsnak"].get("datavalue")]
    if not claims:
        return None
    best = max(claims, key=_point_in_time)
    v = best["mainsnak"]["datavalue"]["value"]
    return float(v["amount"]), v.get("unit", "").rsplit("/", 1)[-1]


def _item_ids(entity: dict, prop: str, limit: int = 3) -> list[str]:
    ids = []
    for c in _claims(entity, prop):
        v = c["mainsnak"].get("datavalue", {}).get("value")
        if isinstance(v, dict) and "id" in v:
            ids.append(v["id"])
    return ids[:limit]


def _website(entity: dict) -> str:
    for c in _claims(entity, "P856"):
        if v := c["mainsnak"].get("datavalue", {}).get("value"):
            return clean_domain(v)
    return ""


def is_company(entity: dict) -> bool:
    return any(entity.get("claims", {}).get(p) for p in COMPANY_PROPS)


def richness(entity: dict) -> int:
    """How much firmographic data an item carries; the real parent company usually has the most."""
    return sum(bool(entity.get("claims", {}).get(p)) for p in COMPANY_PROPS)


def pick_candidate(account: dict, candidates: list[dict]) -> tuple[dict | None, str]:
    """Prefer items whose website matches the account domain, then an exact name match.
    Within each group take the richest item (stock listings, divisions and same-name
    items share a website or name but carry little data), then the best search rank."""
    companies = [e for e in candidates if is_company(e)]

    def best(group):
        return max(group, key=lambda e: (richness(e), -companies.index(e))) if group else None

    if account.get("domain"):
        d = account["domain"]
        by_site = [e for e in companies if (site := _website(e)) and
                   (site == d or site.endswith("." + d) or d.endswith("." + site))]
        if by_site:
            return best(by_site), "domain"
    target = clean_name(account["name"])
    by_name = [e for e in companies
               if (label := clean_name(e.get("labels", {}).get("en", {}).get("value", "")))
               and label.replace(" ", "") == target.replace(" ", "")]
    if by_name:
        return best(by_name), "name"
    return None, "none"


def search_queries(account: dict) -> list[str]:
    """The plain name first; fallbacks only run when it finds no company
    (a bare 'Dow' or 'Bunge' returns surnames and places)."""
    name = account["name"].strip()
    queries = [name, f"{name} Inc", f"{name} company"]
    if account.get("domain"):
        queries.append(account["domain"].split(".")[0])
    return list(dict.fromkeys(queries))


async def enrich_account(client: WikidataClient, account: dict) -> dict:
    candidates: dict[str, dict] = {}
    entity, method = None, "none"
    for query in search_queries(account):
        new_ids = [i for i in await client.search(query) if i not in candidates]
        candidates.update(await client.entities(new_ids))
        entity, method = pick_candidate(account, list(candidates.values()))
        # Stop once the match has data beyond a website; otherwise try the next query.
        if entity and richness(entity) >= 2:
            break
    result = {"account_id": account["account_id"], "wikidata_id": None, "match_method": method,
              "industry": None, "employees": None, "revenue_usd": None, "country": None,
              "website": None, "description": None}
    if not entity:
        return result

    label_ids = _item_ids(entity, "P452") + _item_ids(entity, "P17", 1)
    labels = await client.entities(label_ids, props="labels") if label_ids else {}

    def label(qid):
        return labels.get(qid, {}).get("labels", {}).get("en", {}).get("value")

    emp = _latest_quantity(entity, "P1128")
    rev = _latest_quantity(entity, "P2139")
    revenue_usd = rev[0] * FX_TO_USD[rev[1]] if rev and rev[1] in FX_TO_USD else None
    country = _item_ids(entity, "P17", 1)
    result.update(
        wikidata_id=entity["id"],
        industry="; ".join(filter(None, (label(q) for q in _item_ids(entity, "P452")))) or None,
        employees=int(emp[0]) if emp else None,
        revenue_usd=revenue_usd,
        country=label(country[0]) if country else None,
        website=_website(entity) or None,
        description=entity.get("descriptions", {}).get("en", {}).get("value"),
    )
    return result


async def _run(con: sqlite3.Connection, http: httpx.AsyncClient | None) -> dict:
    accounts = [dict(r) for r in con.execute("SELECT account_id, name, domain FROM accounts")]
    own_http = http is None
    http = http or httpx.AsyncClient(headers={"User-Agent": config.USER_AGENT}, timeout=30)
    client = WikidataClient(con, http, config.ENRICH_CONCURRENCY)
    failures = 0
    try:
        results = await asyncio.gather(*(enrich_account(client, a) for a in accounts), return_exceptions=True)
    finally:
        if own_http:
            await http.aclose()

    con.execute("DELETE FROM enrichment")
    for account, res in zip(accounts, results):
        if isinstance(res, Exception):
            failures += 1
            log.error("enrichment failed for %s: %s", account["name"], res)
            res = {"account_id": account["account_id"], "wikidata_id": None, "match_method": "error",
                   "industry": None, "employees": None, "revenue_usd": None, "country": None,
                   "website": None, "description": None}
        con.execute("""INSERT INTO enrichment VALUES (:account_id, :wikidata_id, :match_method, :industry,
                       :employees, :revenue_usd, :country, :website, :description)""", res)
        # Fill a missing account domain from the matched company's official website.
        if res["website"]:
            con.execute("UPDATE accounts SET domain = ? WHERE account_id = ? AND domain IS NULL",
                        (res["website"], account["account_id"]))
    con.commit()

    matched = sum(1 for r in results if isinstance(r, dict) and r["wikidata_id"])
    stats = {
        "accounts": len(accounts), "matched": matched,
        "match_rate": round(matched / len(accounts), 3) if accounts else 0,
        "by_method": dict(con.execute("SELECT match_method, COUNT(*) FROM enrichment GROUP BY 1").fetchall()),
        "with_employees": con.execute("SELECT COUNT(*) FROM enrichment WHERE employees IS NOT NULL").fetchone()[0],
        "with_revenue": con.execute("SELECT COUNT(*) FROM enrichment WHERE revenue_usd IS NOT NULL").fetchone()[0],
        "with_industry": con.execute("SELECT COUNT(*) FROM enrichment WHERE industry IS NOT NULL").fetchone()[0],
        "api_calls": client.api_calls, "cache_hits": client.cache_hits, "retries": client.retries,
        "rate_limited": client.throttled,
        "failures": failures,
    }
    log.info("enrich %s", stats)
    return stats


def run(con: sqlite3.Connection, http: httpx.AsyncClient | None = None) -> dict:
    return asyncio.run(_run(con, http))
