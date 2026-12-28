"""Sync accounts and contacts into HubSpot CRM.

- Creates the custom properties the pipeline needs (safe to rerun: 409 = exists).
- Upserts companies on a unique key (gtm_account_key) and contacts on email, in
  batches of 100, so a rerun updates records instead of creating duplicates.
- Links each contact to its company.
- Retries 429 and 5xx responses with backoff, honouring Retry-After.
Without HUBSPOT_TOKEN it runs as a dry run and writes the payloads to output/.
"""
import json
import logging
import sqlite3

import httpx
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from . import config

log = logging.getLogger(__name__)

BOOL_OPTIONS = [{"label": "Yes", "value": "true"}, {"label": "No", "value": "false"}]
COMPANY_PROPS = [
    {"name": "gtm_account_key", "label": "GTM account key", "type": "string", "fieldType": "text",
     "hasUniqueValue": True},
    {"name": "icp_tier", "label": "ICP tier", "type": "enumeration", "fieldType": "select",
     "options": [{"label": t, "value": t} for t in "ABC"]},
    {"name": "icp_score", "label": "ICP score", "type": "number", "fieldType": "number"},
    {"name": "icp_use_cases", "label": "ICP use cases", "type": "string", "fieldType": "text"},
    {"name": "icp_rationale", "label": "ICP rationale", "type": "string", "fieldType": "textarea"},
    {"name": "icp_needs_review", "label": "ICP needs review", "type": "bool", "fieldType": "booleancheckbox",
     "options": BOOL_OPTIONS},
    {"name": "gtm_queue", "label": "GTM queue", "type": "string", "fieldType": "text"},
    {"name": "gtm_next_step", "label": "GTM next step", "type": "string", "fieldType": "text"},
    {"name": "gtm_industry", "label": "GTM industry (Wikidata)", "type": "string", "fieldType": "text"},
]
CONTACT_PROPS = [
    {"name": "gtm_sources", "label": "GTM lead sources", "type": "string", "fieldType": "text"},
    {"name": "gtm_touches", "label": "GTM touches", "type": "number", "fieldType": "number"},
    {"name": "simulated_record", "label": "Simulated record", "type": "bool", "fieldType": "booleancheckbox",
     "options": BOOL_OPTIONS},
]


class Retryable(Exception):
    def __init__(self, msg, retry_after=None):
        super().__init__(msg)
        self.retry_after = retry_after


def _wait(rs) -> float:
    exc = rs.outcome.exception()
    if isinstance(exc, Retryable) and exc.retry_after:
        return min(exc.retry_after, 60)
    return wait_exponential(multiplier=1, max=30)(rs)


class HubSpot:
    def __init__(self, token: str, http: httpx.Client | None = None):
        self.http = http or httpx.Client(base_url=config.HUBSPOT_BASE, timeout=30)
        self.headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        self.calls = 0
        self.retries = 0

    def request(self, method: str, path: str, body: dict | None = None, ok=(200, 201, 207)) -> httpx.Response:
        for attempt in Retrying(stop=stop_after_attempt(5), wait=_wait, reraise=True,
                                retry=retry_if_exception(lambda e: isinstance(e, (Retryable, httpx.TransportError)))):
            with attempt:
                if attempt.retry_state.attempt_number > 1:
                    self.retries += 1
                self.calls += 1
                resp = self.http.request(method, path, json=body, headers=self.headers)
                if resp.status_code == 429 or resp.status_code >= 500:
                    ra = resp.headers.get("Retry-After")
                    raise Retryable(f"HTTP {resp.status_code}", float(ra) if ra and ra.isdigit() else None)
        if resp.status_code not in ok:
            raise RuntimeError(f"HubSpot {method} {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp

    def ensure_properties(self, object_type: str, props: list[dict], group: str) -> int:
        created = 0
        for p in props:
            resp = self.request("POST", f"/crm/v3/properties/{object_type}", {**p, "groupName": group},
                                ok=(200, 201, 409))
            created += resp.status_code in (200, 201)
        return created

    def batch_upsert(self, object_type: str, inputs: list[dict]) -> dict:
        totals = {"sent": 0, "created": 0, "updated": 0, "failed": 0}
        for i in range(0, len(inputs), config.HUBSPOT_BATCH):
            chunk = inputs[i:i + config.HUBSPOT_BATCH]
            data = self.request("POST", f"/crm/v3/objects/{object_type}/batch/upsert", {"inputs": chunk}).json()
            results = data.get("results", [])
            totals["sent"] += len(chunk)
            totals["created"] += sum(1 for r in results if r.get("new") is True)
            totals["updated"] += sum(1 for r in results if r.get("new") is not True)
            totals["failed"] += len(chunk) - len(results)
            for err in data.get("errors", []):
                log.error("%s upsert error: %s", object_type, err.get("message"))
        return totals

    def ids_by(self, object_type: str, id_property: str, keys: list[str]) -> dict[str, str]:
        out = {}
        for i in range(0, len(keys), config.HUBSPOT_BATCH):
            chunk = keys[i:i + config.HUBSPOT_BATCH]
            data = self.request("POST", f"/crm/v3/objects/{object_type}/batch/read", {
                "idProperty": id_property, "properties": [id_property],
                "inputs": [{"id": k} for k in chunk]}).json()
            for r in data.get("results", []):
                out[str(r["properties"][id_property]).lower()] = r["id"]
        return out

    def associate(self, pairs: list[tuple[str, str]]) -> int:
        done = 0
        for i in range(0, len(pairs), config.HUBSPOT_BATCH):
            chunk = pairs[i:i + config.HUBSPOT_BATCH]
            self.request("POST", "/crm/v4/associations/contacts/companies/batch/associate/default",
                         {"inputs": [{"from": {"id": c}, "to": {"id": co}} for c, co in chunk]})
            done += len(chunk)
        return done


def build_payloads(con: sqlite3.Connection) -> tuple[list[dict], list[dict], list[tuple[str, str]]]:
    companies = []
    for r in con.execute("""
            SELECT a.account_key, a.name, a.domain, e.industry, e.employees, e.revenue_usd, e.country,
                   s.final_tier, COALESCE(s.llm_score, s.rules_score) AS score, s.use_cases, s.rationale,
                   s.needs_review, ro.queue, ro.next_step
            FROM accounts a
            LEFT JOIN enrichment e USING (account_id)
            LEFT JOIN scores s USING (account_id)
            LEFT JOIN routing ro USING (account_id)
            ORDER BY a.account_id"""):
        props = {
            "gtm_account_key": r["account_key"], "name": r["name"], "domain": r["domain"],
            "numberofemployees": r["employees"], "annualrevenue": round(r["revenue_usd"]) if r["revenue_usd"] else None,
            "country": r["country"], "gtm_industry": r["industry"], "icp_tier": r["final_tier"],
            "icp_score": r["score"], "icp_use_cases": r["use_cases"], "icp_rationale": r["rationale"],
            "icp_needs_review": "true" if r["needs_review"] else "false",
            "gtm_queue": r["queue"], "gtm_next_step": r["next_step"],
        }
        companies.append({"idProperty": "gtm_account_key", "id": r["account_key"],
                          "properties": {k: str(v) for k, v in props.items() if v is not None}})
    contacts, pairs = [], []
    for r in con.execute("""SELECT c.email, c.first_name, c.last_name, c.title, c.sources, c.touches, c.simulated,
                                   a.account_key
                            FROM contacts c LEFT JOIN accounts a USING (account_id) ORDER BY c.contact_id"""):
        props = {"email": r["email"], "firstname": r["first_name"], "lastname": r["last_name"],
                 "jobtitle": r["title"], "gtm_sources": r["sources"], "gtm_touches": r["touches"],
                 "simulated_record": "true" if r["simulated"] else "false"}
        contacts.append({"idProperty": "email", "id": r["email"],
                         "properties": {k: str(v) for k, v in props.items() if v is not None}})
        if r["account_key"]:
            pairs.append((r["email"], r["account_key"]))
    return companies, contacts, pairs


def _log_sync(con, obj, totals, dry):
    con.execute("INSERT INTO sync_log (object, sent, created, updated, failed, dry_run) VALUES (?,?,?,?,?,?)",
                (obj, totals["sent"], totals["created"], totals["updated"], totals["failed"], int(dry)))


def run(con: sqlite3.Connection, client: HubSpot | None = None) -> dict:
    companies, contacts, pairs = build_payloads(con)
    if client is None and not config.HUBSPOT_TOKEN:
        config.OUT_DIR.mkdir(exist_ok=True)
        path = config.OUT_DIR / "hubspot_payloads.json"
        path.write_text(json.dumps({"companies": companies, "contacts": contacts}, indent=1))
        for obj, n in (("companies", len(companies)), ("contacts", len(contacts))):
            _log_sync(con, obj, {"sent": n, "created": 0, "updated": 0, "failed": 0}, True)
        con.commit()
        log.warning("HUBSPOT_TOKEN not set: dry run, payloads written to %s", path)
        return {"dry_run": True, "companies": len(companies), "contacts": len(contacts), "associations": len(pairs)}

    hs = client or HubSpot(config.HUBSPOT_TOKEN)
    new_props = hs.ensure_properties("companies", COMPANY_PROPS, "companyinformation")
    new_props += hs.ensure_properties("contacts", CONTACT_PROPS, "contactinformation")
    co = hs.batch_upsert("companies", companies)
    ct = hs.batch_upsert("contacts", contacts)
    company_ids = hs.ids_by("companies", "gtm_account_key", [c["id"] for c in companies])
    contact_ids = hs.ids_by("contacts", "email", [c["id"] for c in contacts])
    linked = hs.associate([(contact_ids[e], company_ids[k.lower()]) for e, k in pairs
                           if e in contact_ids and k.lower() in company_ids])
    _log_sync(con, "companies", co, False)
    _log_sync(con, "contacts", ct, False)
    con.commit()
    stats = {"dry_run": False, "properties_created": new_props, "companies": co, "contacts": ct,
             "associations": linked, "api_calls": hs.calls, "retries": hs.retries}
    log.info("hubspot %s", stats)
    return stats
