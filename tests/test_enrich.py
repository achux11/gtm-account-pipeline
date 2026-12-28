import httpx
import respx

from gtm import config, enrich


def entity(qid, label, site=None, industry="Q1", employees=None, revenue=None):
    claims = {}
    if site:
        claims["P856"] = [{"rank": "normal", "mainsnak": {"datavalue": {"value": site}}}]
    if industry:
        claims["P452"] = [{"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": industry}}}}]
    if employees:
        claims["P1128"] = [
            {"rank": "normal", "mainsnak": {"datavalue": {"value": {"amount": f"+{n}", "unit": "1"}}},
             "qualifiers": {"P585": [{"datavalue": {"value": {"time": t}}}]}} for n, t in employees]
    if revenue:
        claims["P2139"] = [{"rank": "normal", "mainsnak": {"datavalue": {"value": {
            "amount": f"+{revenue[0]}", "unit": f"http://www.wikidata.org/entity/{revenue[1]}"}}}}]
    claims["P17"] = [{"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": "Q30"}}}}]
    return {"id": qid, "labels": {"en": {"value": label}}, "descriptions": {"en": {"value": "company"}},
            "claims": claims}


def test_pick_candidate_prefers_domain_match():
    account = {"name": "Target Corporation", "domain": "target.com"}
    wrong = entity("Q1", "Target Corporation", site="target-other.com")
    right = entity("Q2", "Target", site="https://corporate.target.com")
    chosen, method = enrich.pick_candidate(account, [wrong, right])
    assert chosen["id"] == "Q2" and method == "domain"


def test_pick_candidate_rejects_non_companies():
    song = {"id": "Q9", "labels": {"en": {"value": "Shell"}}, "claims": {}}
    assert enrich.pick_candidate({"name": "Shell", "domain": None}, [song]) == (None, "none")


def test_latest_quantity_uses_point_in_time():
    e = entity("Q1", "X", employees=[(100, "+2019-00-00T00:00:00Z"), (250, "+2024-00-00T00:00:00Z")])
    assert enrich._latest_quantity(e, "P1128") == (250.0, "1")


def _mock_wikidata(router, flaky=False):
    calls = {"n": 0}

    def handler(request):
        p = dict(request.url.params)
        assert "maxlag" not in p          # read-only client: no maxlag
        calls["n"] += 1
        if flaky and calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        if p["action"] == "wbsearchentities":
            return httpx.Response(200, json={"search": [{"id": "Q319642"}]})
        if "claims" in p["props"]:
            return httpx.Response(200, json={"entities": {"Q319642": entity(
                "Q319642", "Chevron", site="https://www.chevron.com", industry="Q862571",
                employees=[(45298, "+2023-00-00T00:00:00Z")], revenue=(200_949_000_000, "Q4917"))}})
        return httpx.Response(200, json={"entities": {
            "Q862571": {"labels": {"en": {"value": "petroleum industry"}}},
            "Q30": {"labels": {"en": {"value": "United States"}}}}})

    router.get(config.WIKIDATA_API).mock(side_effect=handler)
    return calls


def test_enrich_run_with_retry_and_cache(con, monkeypatch):
    monkeypatch.setattr(config, "ENRICH_MIN_INTERVAL", 0.0)
    con.execute("INSERT INTO accounts VALUES (1, 'name:chevron', 'Chevron', NULL, 1, 1)")
    with respx.mock() as router:
        calls = _mock_wikidata(router, flaky=True)
        stats = enrich.run(con)
        assert stats["matched"] == 1 and stats["retries"] == 1 and stats["rate_limited"] == 1
        row = con.execute("SELECT * FROM enrichment").fetchone()
        assert row["industry"] == "petroleum industry" and row["employees"] == 45298
        assert row["revenue_usd"] == 200_949_000_000 and row["country"] == "United States"
        # The missing domain is filled from the official website.
        assert con.execute("SELECT domain FROM accounts").fetchone()[0] == "chevron.com"

        before = calls["n"]
        stats2 = enrich.run(con)
        assert calls["n"] == before and stats2["api_calls"] == 0 and stats2["cache_hits"] >= 3


def test_calls_are_spaced_out(con, monkeypatch):
    import asyncio
    import time
    monkeypatch.setattr(config, "ENRICH_MIN_INTERVAL", 0.2)

    async def go():
        async with httpx.AsyncClient() as http:
            client = enrich.WikidataClient(con, http, concurrency=3)
            start = time.monotonic()
            await asyncio.gather(*(client.search(n) for n in ("a", "b", "c", "d")))
            return time.monotonic() - start

    with respx.mock() as router:
        router.get(config.WIKIDATA_API).mock(return_value=httpx.Response(200, json={"search": []}))
        assert asyncio.run(go()) >= 0.6          # 4 calls, at least 0.2 s apart


def test_pick_candidate_prefers_the_richer_item_with_the_same_website():
    account = {"name": "Netflix", "domain": "netflix.com"}
    service = entity("Q1", "Netflix", site="netflix.com", industry=None)
    company = entity("Q2", "Netflix, Inc.", site="https://www.netflix.com", employees=[(13000, "+2023")],
                     revenue=(33e9, "Q4917"))
    chosen, method = enrich.pick_candidate(account, [service, company])
    assert chosen["id"] == "Q2" and method == "domain"


def test_fallback_search_finds_company_hidden_behind_surnames(con, monkeypatch):
    monkeypatch.setattr(config, "ENRICH_MIN_INTERVAL", 0.0)
    con.execute("INSERT INTO accounts VALUES (1, 'dow.com', 'Dow', 'dow.com', 1, 1)")
    searches = []

    def handler(request):
        p = dict(request.url.params)
        if p["action"] == "wbsearchentities":
            searches.append(p["search"])
            return httpx.Response(200, json={"search": [{"id": "Q9" if p["search"] == "Dow Inc" else "Q8"}]})
        if "claims" in p["props"]:
            ents = {"Q8": {"id": "Q8", "labels": {"en": {"value": "Dow"}}, "claims": {}},     # a surname
                    "Q9": entity("Q9", "Dow Inc.", site="dow.com", employees=[(36000, "+2023")])}
            return httpx.Response(200, json={"entities": {q: ents[q] for q in p["ids"].split("|")}})
        return httpx.Response(200, json={"entities": {}})

    with respx.mock() as router:
        router.get(config.WIKIDATA_API).mock(side_effect=handler)
        enrich.run(con)
    assert searches == ["Dow", "Dow Inc"]
    row = con.execute("SELECT wikidata_id, employees FROM enrichment").fetchone()
    assert tuple(row) == ("Q9", 36000)
