import asyncio

from conftest import FakeClaude, tool_response
from gtm import route, score

GOOD = {"tier": "A", "fit_score": 88, "use_cases": ["accounts_payable", "procurement"],
        "rationale": "Large oil and gas company with heavy procurement and invoice volume.",
        "confidence": "high", "needs_human_review": False}
FACTS = {"name": "Chevron", "domain": "chevron.com", "industry": "petroleum industry", "employees": 45000,
         "revenue_usd": 200e9, "messages": ["We match supplier invoices by hand"]}


def test_rules_score_bands():
    assert score.rules_score(FACTS) == 95                        # 30 employees + 30 revenue + 30 industry + 5 intent
    small_software = {"industry": "software industry", "employees": 300, "revenue_usd": 5e7}
    assert score.tier_for(score.rules_score(small_software)) == "C"
    assert score.rules_score({}) == 25                           # unknowns score low, never high
    assert [score.tier_for(s) for s in (75, 74, 45, 44)] == ["A", "B", "B", "C"]


def _assess(client):
    return asyncio.run(score.assess(client, {**FACTS, "rules_score": 100}, asyncio.Semaphore(1)))


def test_valid_output_first_try():
    res = _assess(FakeClaude(tool_response(GOOD)))
    assert res["status"] == "ok" and res["assessment"].tier == "A" and res["attempts"] == 1


def test_invalid_output_is_repaired_with_error_feedback():
    bad = {**GOOD, "tier": "A", "fit_score": 50}                 # tier and score disagree
    client = FakeClaude(tool_response(bad, "t1"), tool_response(GOOD, "t2"))
    res = _assess(client)
    assert res["status"] == "repaired" and res["attempts"] == 2
    feedback = client.calls[1]["messages"][-1]["content"][0]
    assert feedback["type"] == "tool_result" and feedback["is_error"] and "fit_score" in feedback["content"]


def test_unknown_use_case_and_long_rationale_rejected():
    for bad in ({**GOOD, "use_cases": ["world_peace"]}, {**GOOD, "rationale": "word " * 61}):
        res = _assess(FakeClaude(*[tool_response(bad)] * 3))
        assert res["status"] == "fallback" and res["assessment"] is None


def test_api_error_falls_back_to_rules():
    res = _assess(FakeClaude(RuntimeError("overloaded")))
    assert res["status"] == "fallback" and "api_error" in res["error"]


def test_fallback_is_flagged_for_review(con):
    con.execute("INSERT INTO accounts VALUES (1, 'chevron.com', 'Chevron', 'chevron.com', 1, 3)")
    con.execute("INSERT INTO enrichment VALUES (1, 'Q319642', 'domain', 'petroleum industry', 45000, 2e11,"
                " 'United States', 'chevron.com', 'oil company')")
    stats = score.run(con, client=FakeClaude(*[tool_response({"tier": "Z"})] * 3))
    row = con.execute("SELECT * FROM scores").fetchone()
    assert stats["llm_fallback"] == 1
    assert row["final_tier"] == row["rules_tier"] == "A" and row["needs_review"] == 1


def test_routing_rules():
    assert route.decide("A", "United States", False)[0] == "Founders"
    assert route.decide("B", "Germany", False)[0] == "AE - International"
    assert route.decide("B", "United States", False)[0] == "AE - North America"
    assert route.decide("C", None, False)[0] == "Marketing nurture"
    assert route.decide("A", "United States", True)[0] == "RevOps review"


def test_account_without_enrichment_goes_to_review(con):
    con.execute("INSERT INTO accounts VALUES (1, 'name:mystery', 'Mystery Co', NULL, 0, 1)")
    score.run(con, client=None)
    assert con.execute("SELECT needs_review FROM scores").fetchone()[0] == 1


def test_size_estimated_from_revenue_and_weak_fit_capped():
    # Revenue known, employees missing: not treated as a small company.
    assert score.tier_for(score.rules_score({"industry": "petroleum industry", "revenue_usd": 176e9})) == "A"
    # A huge bank is still capped at Tier B by the ICP.
    bank = {"industry": "financial services", "employees": 270000, "revenue_usd": 177e9}
    assert score.tier_for(score.rules_score(bank)) == "B"
    # 'software industry' must not count as process-heavy just because it says 'industry'.
    assert score.industry_fit("software industry") == "weak"
    assert score.industry_fit("pharmaceutical industry; biotechnology") == "process"
