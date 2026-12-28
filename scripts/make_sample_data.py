"""Generate the SIMULATED lead sources used by the pipeline.

The target account list uses real public company names. The people, emails,
event scans and inbound form messages are simulated with a fixed seed so the
run is reproducible. Every simulated row is flagged `simulated=true` and is
never meant to be emailed.

Run:  python scripts/make_sample_data.py
"""
import csv
import random
from datetime import date
from pathlib import Path

from faker import Faker

SEED = 42
RAW = Path(__file__).resolve().parents[1] / "data" / "raw"

# Real companies with their public websites (used for the target list and to
# build simulated contact emails). Some websites are left blank or messy on
# purpose: enrichment has to fill or clean them.
COMPANIES = {
    "ExxonMobil": "exxonmobil.com", "Chevron": "chevron.com", "ConocoPhillips": "conocophillips.com",
    "Phillips 66": "phillips66.com", "Valero Energy": "valero.com", "Marathon Petroleum": "marathonpetroleum.com",
    "Occidental Petroleum": "oxy.com", "Halliburton": "halliburton.com", "SLB": "slb.com",
    "Baker Hughes": "bakerhughes.com", "Dow": "dow.com", "LyondellBasell": "lyondellbasell.com",
    "DuPont": "dupont.com", "3M": "3m.com", "Caterpillar": "caterpillar.com", "Deere & Company": "deere.com",
    "Honeywell": "honeywell.com", "GE Aerospace": "geaerospace.com", "Boeing": "boeing.com",
    "Lockheed Martin": "lockheedmartin.com", "Procter & Gamble": "pg.com", "PepsiCo": "pepsico.com",
    "The Coca-Cola Company": "coca-colacompany.com", "Kraft Heinz": "kraftheinzcompany.com",
    "General Mills": "generalmills.com", "Kellanova": "kellanova.com", "Tyson Foods": "tysonfoods.com",
    "Archer Daniels Midland": "adm.com", "Bunge": "bunge.com", "Cargill": "cargill.com", "Walmart": "walmart.com",
    "Target Corporation": "target.com", "Costco": "costco.com", "Kroger": "kroger.com", "The Home Depot": "homedepot.com",
    "Lowe's": "lowes.com", "Ford Motor Company": "ford.com", "General Motors": "gm.com", "Tesla": "tesla.com",
    "Pfizer": "pfizer.com", "Johnson & Johnson": "jnj.com", "Merck & Co.": "merck.com", "AbbVie": "abbvie.com",
    "UPS": "ups.com", "FedEx": "fedex.com", "Nucor": "nucor.com", "Alcoa": "alcoa.com",
    "Freeport-McMoRan": "fcx.com", "Duke Energy": "duke-energy.com", "Southern Company": "southerncompany.com",
    "Sysco": "sysco.com", "McKesson": "mckesson.com", "Cardinal Health": "cardinalhealth.com",
    "Whirlpool": "whirlpool.com", "Nike": "nike.com", "Siemens": "siemens.com", "BASF": "basf.com",
    "Shell": "shell.com", "BP": "bp.com", "Nestlé": "nestle.com", "Unilever": "unilever.com", "Bayer": "bayer.com",
    "Netflix": "netflix.com", "Salesforce": "salesforce.com", "Adobe": "adobe.com", "Spotify": "spotify.com",
    "Airbnb": "airbnb.com", "Zoom": "zoom.com", "Snowflake": "snowflake.com", "Pinterest": "pinterest.com",
    "JPMorgan Chase": "jpmorganchase.com", "Goldman Sachs": "goldmansachs.com", "Visa": "visa.com",
    "Mastercard": "mastercard.com", "The Walt Disney Company": "disney.com",
    "Allbirds": "allbirds.com", "Warby Parker": "warbyparker.com", "Glossier": "glossier.com",
    "Sweetgreen": "sweetgreen.com", "Duolingo": "duolingo.com", "Figma": "figma.com", "Blue Apron": "blueapron.com",
}

# Companies that only show up through inbound and events (account discovery).
DISCOVERED = {
    "Dollar General": "dollargeneral.com", "The Hershey Company": "thehersheycompany.com",
    "Cummins": "cummins.com", "Paccar": "paccar.com", "Hess": "hess.com", "Mondelez International": "mondelezinternational.com",
    "Colgate-Palmolive": "colgatepalmolive.com", "Emerson Electric": "emerson.com",
}

FREEMAIL = ["gmail.com", "yahoo.com", "outlook.com"]
TITLES = ["VP Finance", "Controller", "Director of Procurement", "AP Manager", "CFO", "Head of Supply Chain",
          "Procurement Analyst", "Finance Transformation Lead", "IT Director", "Shared Services Manager",
          "Marketing Coordinator", "Software Engineer"]
EVENTS = ["SAP Sapphire 2026", "Gartner CFO Summit 2026", "ProcureCon 2026"]
MESSAGES = [
    "We match thousands of supplier invoices by hand every month and want to automate it.",
    "Interested in speeding up our month-end close across 40 entities.",
    "Looking at AI for purchase order exceptions after our SAP S/4HANA migration.",
    "Our demand planning team spends days reconciling spreadsheets.",
    "Curious how agents handle three-way match exceptions.",
    "Just browsing, saw your talk.",
    "Can you send pricing?",
    "Exploring automation for vendor onboarding and compliance checks.",
]


def messy_name(name: str, rng: random.Random) -> str:
    """Return the kind of variant people type into booth scanners and forms."""
    base = name.replace("The ", "")
    variants = [
        name, base, base.upper(), base.lower(), base + " Inc.", base + " Corp", base + " Corporation",
        base.replace("&", "and"), base.replace(" ", ""), base + ", LLC", "  " + base + " ",
    ]
    return rng.choice(variants)


def messy_site(domain: str, rng: random.Random) -> str:
    return rng.choice([domain, "www." + domain, "https://www." + domain + "/", "http://" + domain, domain.upper(), ""])


def main() -> None:
    rng = random.Random(SEED)
    fake = Faker()
    Faker.seed(SEED)
    RAW.mkdir(parents=True, exist_ok=True)

    # 1. Target account list (real names). About 1 in 6 has no website, and a
    #    few appear twice under a different spelling, like a hand-merged list.
    with open(RAW / "target_accounts.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["company_name", "website"])
        for name, domain in COMPANIES.items():
            site = "" if rng.random() < 0.17 else messy_site(domain, rng)
            w.writerow([name, site])
        for name in rng.sample(list(COMPANIES), 8):
            w.writerow([messy_name(name, rng), messy_site(COMPANIES[name], rng)])

    # 2. People pool (simulated), weighted toward process-heavy industries.
    all_cos = {**COMPANIES, **DISCOVERED}
    names = list(all_cos)
    people = []
    for _ in range(260):
        co = rng.choice(names)
        first, last = fake.first_name(), fake.last_name()
        domain = rng.choice(FREEMAIL) if rng.random() < 0.08 else all_cos[co]
        email = f"{first}.{last}@{domain}".lower()
        people.append({"first": first, "last": last, "email": email, "company": co, "title": rng.choice(TITLES)})

    # 3. Event badge scans: some people are scanned at more than one booth or
    #    event, with the email typed in a different case.
    with open(RAW / "event_contacts.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["first_name", "last_name", "email", "company", "title", "event", "simulated"])
        for p in rng.sample(people, 200):
            for _ in range(rng.choice([1, 1, 1, 2, 3])):
                email = p["email"].upper() if rng.random() < 0.2 else p["email"]
                w.writerow([p["first"], p["last"], email, messy_name(p["company"], rng), p["title"],
                            rng.choice(EVENTS), "true"])

    # 4. Inbound website forms: some overlap with event contacts.
    with open(RAW / "inbound_forms.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["first_name", "last_name", "email", "company", "website", "message", "submitted_at", "simulated"])
        for p in rng.sample(people, 120):
            domain = p["email"].split("@")[1]
            site = "" if domain in FREEMAIL else messy_site(domain, rng)
            w.writerow([p["first"], p["last"], p["email"], messy_name(p["company"], rng), site,
                        rng.choice(MESSAGES), fake.date_between_dates(date(2026, 10, 1), date(2026, 12, 20)).isoformat(), "true"])

    print("wrote", *[p.name for p in RAW.glob("*.csv")])


if __name__ == "__main__":
    main()
