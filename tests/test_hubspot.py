import json

import httpx
import respx

from gtm import config, hubspot

BASE = config.HUBSPOT_BASE


def _seed(con, n_accounts=3, contacts_per=40):
    for i in range(1, n_accounts + 1):
        con.execute("INSERT INTO accounts VALUES (?,?,?,?,1,1)", (i, f"co{i}.com", f"Co {i}", f"co{i}.com"))
        con.execute("INSERT INTO scores VALUES (?,80,'A','A',85,'procurement','Fits.','high',0,1,'ok','A','m')",
                    (i,))
        con.execute("INSERT INTO routing VALUES (?, 'Founders', 'Call')", (i,))
        for j in range(contacts_per):
            con.execute("""INSERT INTO contacts (email, first_name, last_name, title, account_id, sources, touches,
                           simulated) VALUES (?,?,?,?,?,?,?,1)""",
                        (f"p{j}@co{i}.com", "P", str(j), "CFO", i, "event_scan", 1))


def test_dry_run_writes_payloads(con, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HUBSPOT_TOKEN", "")
    monkeypatch.setattr(config, "OUT_DIR", tmp_path)
    _seed(con, 2, 2)
    stats = hubspot.run(con)
    payload = json.loads((tmp_path / "hubspot_payloads.json").read_text())
    assert stats["dry_run"] and len(payload["companies"]) == 2 and len(payload["contacts"]) == 4
    company = payload["companies"][0]
    assert company["idProperty"] == "gtm_account_key" and company["properties"]["icp_tier"] == "A"
    assert all(isinstance(v, str) for v in company["properties"].values())


def test_live_sync_batches_retries_and_links(con):
    _seed(con, 3, 40)        # 120 contacts -> 2 upsert batches
    upsert_sizes = []
    rate_limited = {"done": False}

    def upsert(request):
        body = json.loads(request.content)
        if not rate_limited["done"]:
            rate_limited["done"] = True
            return httpx.Response(429, headers={"Retry-After": "1"})
        upsert_sizes.append(len(body["inputs"]))
        return httpx.Response(200, json={"results": [{"id": str(i), "new": True} for i, _ in
                                                     enumerate(body["inputs"])]})

    def read(request):
        body = json.loads(request.content)
        prop = body["idProperty"]
        return httpx.Response(200, json={"results": [
            {"id": f"id-{x['id']}", "properties": {prop: x["id"]}} for x in body["inputs"]]})

    with respx.mock(base_url=BASE) as router:
        props = router.post(url__regex=r"/crm/v3/properties/\w+").mock(return_value=httpx.Response(409))
        router.post(url__regex=r"/crm/v3/objects/\w+/batch/upsert").mock(side_effect=upsert)
        router.post(url__regex=r"/crm/v3/objects/\w+/batch/read").mock(side_effect=read)
        assoc = router.post("/crm/v4/associations/contacts/companies/batch/associate/default").mock(
            return_value=httpx.Response(201, json={"results": []}))
        client = hubspot.HubSpot("test-token", httpx.Client(base_url=BASE))
        stats = hubspot.run(con, client)

    assert props.call_count == len(hubspot.COMPANY_PROPS) + len(hubspot.CONTACT_PROPS)
    assert stats["properties_created"] == 0                     # all existed (409) and that is fine
    assert upsert_sizes == [3, 100, 20]                         # companies, then contacts in batches of 100
    assert stats["companies"]["created"] == 3 and stats["contacts"]["created"] == 120
    assert stats["retries"] == 1 and stats["associations"] == 120 and assoc.call_count == 2
    first = json.loads(assoc.calls[0].request.content)["inputs"][0]
    assert first == {"from": {"id": "id-p0@co1.com"}, "to": {"id": "id-co1.com"}}
