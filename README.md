# GTM Account Pipeline: from messy leads to scored, routed CRM records

A Python pipeline that does the account-intelligence work a go-to-market team
does by hand: it merges a target account list, event badge scans and inbound
form fills into clean, deduplicated accounts and contacts, enriches each
company with firmographics, scores it against an ideal customer profile with
rules plus Claude, routes it to the right queue, syncs everything into HubSpot,
and writes meeting-prep briefs for the best accounts.

```
target_accounts.csv ─┐
event_contacts.csv  ─┼─> ingest ─> dedupe ─> enrich ─> score ─> route ─> sync ─> briefs
inbound_forms.csv   ─┘    (SQLite)  accounts  Wikidata  rules +   queue +  HubSpot  Claude
                                    contacts            Claude    next step CRM      Markdown
```

## What each stage does

| Stage | What it does | How it stays reliable |
|---|---|---|
| **ingest** | Loads the three sources into `raw_records` unchanged | Raw data kept for lineage |
| **dedupe** | Merges rows into one account per company and one contact per email | Matches on company domain, a normalized name key (`Exxon Mobil Corp` = `ExxonMobil`), then fuzzy names (score ≥ 92, blocked by first letter). Personal emails (gmail) still match through the company name. `account_records` keeps which rule merged each row |
| **enrich** | Adds industry, employees, revenue, country and website from Wikidata (free, no key) | Prefers the candidate whose official website matches the account domain. Async with a concurrency cap, retries 429/5xx with backoff and `Retry-After`, calls are spaced out and a 429 pauses every caller, and every response is cached in SQLite so reruns make zero calls |
| **score** | Rules score (size, revenue, industry, inbound intent) plus a Claude assessment: tier, score, use cases, rationale, confidence | Forced tool call with a JSON schema, validated with Pydantic (tier must agree with score, use cases from a fixed list, rationale ≤ 60 words). Invalid output is sent back with the error for one repair; if it still fails, the account keeps the rules tier and is flagged for review, so nothing invalid reaches the CRM. Accounts with no firmographics also go to review |
| **route** | Founders (Tier A), AE North America or International (Tier B), marketing nurture (Tier C), RevOps review (flagged) | Each queue has one clear next step |
| **sync** | Upserts companies and contacts into HubSpot and links each contact to its company | Creates custom properties (rerun-safe), upserts on a unique key so reruns update instead of duplicating, batches of 100, retries 429/5xx. Without a token it writes the payloads to `output/` as a dry run |
| **briefs** | Meeting-prep brief for the top Tier A accounts | Uses only pipeline facts; says "unknown" instead of guessing |

## Data

- **Target account list:** real public company names (82 companies), with
  blank and messy websites and 8 re-spelled duplicate rows on purpose.
- **Event scans and inbound forms are simulated** (`scripts/make_sample_data.py`,
  fixed seed): Faker names, typed company-name variants, repeat scans, mixed-case
  emails and some gmail addresses. Every simulated contact is flagged
  `simulated_record = true` in HubSpot and is not meant to be emailed.
- **Enrichment is real** (live Wikidata data).

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q                      # 23 tests, no network needed

read -s ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY
read -s HUBSPOT_TOKEN && export HUBSPOT_TOKEN   # HubSpot service key (optional)
python -m gtm all                        # every stage, then a summary
python evals/run_eval.py                 # tiers vs hand labels
```

Stages can also run one at a time: `python -m gtm enrich score route`.
Without `ANTHROPIC_API_KEY` the score uses rules only; without `HUBSPOT_TOKEN`
the sync is a dry run.

## Evaluation

`evals/icp_labels.csv` holds one hand label (A, B or C) per account against the
ICP written in `gtm/score.py`. `evals/run_eval.py` reports accuracy, Tier A
precision and recall, the confusion matrix and every miss, for rules only and
for rules plus Claude.

The labels and the scoring rules were both written for this project, and the rules
were revised once after the first evaluation run (a keyword bug, size estimated from
whichever of employees or revenue is known, and a Tier B cap for weak-fit industries).
Treat the numbers as a sanity check on the rules, not a held-out test.

## Results

Filled in from a real run (`python -m gtm report` and `python evals/run_eval.py`).

## Tests

`pytest` covers name, domain and email cleaning; merge rules on fixtures and
on the full sample; rules scoring and tier bands; Claude output that is valid,
repaired after an error message, rejected and falling back, or failing at the
API; Wikidata candidate choice, retry on 429 and cache reuse; and HubSpot dry
run, batching, retry on 429, and contact-to-company links. All HTTP is mocked.
