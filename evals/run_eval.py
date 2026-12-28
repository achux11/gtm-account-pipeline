"""Compare ICP tiers with hand labels.

Labels live in evals/icp_labels.csv (one judgement per account against the ICP
written in gtm/score.py). Run after `python -m gtm all`:

    python evals/run_eval.py
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gtm import db  # noqa: E402

LABELS = Path(__file__).with_name("icp_labels.csv")


def evaluate(con, labels_path: Path = LABELS) -> dict:
    labels = {r["account_name"]: r["expected_tier"] for r in csv.DictReader(open(labels_path, encoding="utf-8"))}
    rows = con.execute("""SELECT a.name, s.rules_tier, s.llm_tier, s.final_tier, s.llm_status, s.needs_review,
                                 (e.employees IS NOT NULL OR e.revenue_usd IS NOT NULL OR e.industry IS NOT NULL)
                                     AS has_data
                          FROM accounts a JOIN scores s USING (account_id)
                          LEFT JOIN enrichment e USING (account_id)""").fetchall()
    scored = [r for r in rows if r["name"] in labels]
    if not scored:
        return {"error": "no labelled accounts found; run the pipeline first"}

    def report(col: str, only_with_data: bool = False) -> dict:
        pool = [r for r in scored if r["has_data"]] if only_with_data else scored
        pairs = [(labels[r["name"]], r[col]) for r in pool if r[col]]
        if not pairs:
            return {}
        correct = sum(e == p for e, p in pairs)
        tp = sum(e == "A" and p == "A" for e, p in pairs)
        pred_a = sum(p == "A" for _, p in pairs)
        true_a = sum(e == "A" for e, _ in pairs)
        return {
            "n": len(pairs),
            "accuracy": round(correct / len(pairs), 3),
            "tier_A_precision": round(tp / pred_a, 3) if pred_a else None,
            "tier_A_recall": round(tp / true_a, 3) if true_a else None,
            "confusion_expected_to_predicted": dict(Counter(f"{e}->{p}" for e, p in pairs)),
            "misses": sorted(f"{r['name']} (label {labels[r['name']]}, got {r[col]})"
                             for r in pool if r[col] and r[col] != labels[r["name"]]),
        }

    return {
        "labelled_accounts": len(scored),
        "accounts_with_firmographics": sum(1 for r in scored if r["has_data"]),
        "rules_only": report("rules_tier"),
        "rules_only_on_enriched_accounts": report("rules_tier", only_with_data=True),
        "rules_plus_llm": report("final_tier"),
        "llm_status": dict(Counter(r["llm_status"] for r in scored)),
        "flagged_for_review": sum(r["needs_review"] for r in scored),
    }


if __name__ == "__main__":
    result = evaluate(db.connect())
    print(json.dumps(result, indent=2))
    out = Path(__file__).resolve().parents[1] / "output"
    out.mkdir(exist_ok=True)
    (out / "eval_results.json").write_text(json.dumps(result, indent=2))
