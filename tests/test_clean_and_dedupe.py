import csv

from gtm import dedupe, ingest
from gtm.normalize import clean_domain, clean_email, clean_name, email_domain, name_key


def test_clean_name_removes_suffixes_and_accents():
    assert clean_name("The Coca-Cola Company") == "coca cola"
    assert clean_name("  Nestlé ") == "nestle"
    assert clean_name("Procter & Gamble") == clean_name("Procter and Gamble")
    assert name_key("Exxon Mobil Corp.") == name_key("ExxonMobil")


def test_clean_domain_and_email():
    assert clean_domain("HTTPS://www.Chevron.com/about?x=1") == "chevron.com"
    assert clean_domain("") == "" and clean_domain("not a site") == ""
    assert clean_email(" Jane.Doe@DOW.com ") == "jane.doe@dow.com"
    assert clean_email("jane at dow") == ""
    assert email_domain("x@gmail.com") == "" and email_domain("x@dow.com") == "dow.com"


def _write(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def test_dedupe_merges_variants_and_keeps_distinct_companies(con, tmp_path):
    _write(tmp_path / "target_accounts.csv", ["company_name", "website"],
           [["ExxonMobil", ""], ["General Mills", "generalmills.com"], ["General Motors", "gm.com"]])
    _write(tmp_path / "event_contacts.csv",
           ["first_name", "last_name", "email", "company", "title", "event", "simulated"],
           [["Ann", "Lee", "ANN.LEE@EXXONMOBIL.COM", "Exxon Mobil Corp", "CFO", "E1", "true"],
            ["Ann", "Lee", "ann.lee@exxonmobil.com", "EXXONMOBIL", "CFO", "E2", "true"],
            ["Bo", "Ng", "bo.ng@gmail.com", "General Mills Inc.", "AP Manager", "E1", "true"],
            ["Cy", "Ra", "cy.ra@gm.com", "GM", "Controller", "E1", "true"]])
    _write(tmp_path / "inbound_forms.csv",
           ["first_name", "last_name", "email", "company", "website", "message", "submitted_at", "simulated"],
           [["Di", "Ko", "di.ko@hess.com", "Hess Corporation", "hess.com", "Invoice matching", "2026-11-01", "true"]])
    ingest.run(con, tmp_path)
    stats = dedupe.run(con)

    names = {r["name"]: r for r in con.execute("SELECT * FROM accounts")}
    assert set(names) == {"ExxonMobil", "General Mills", "General Motors", "Hess Corporation"}
    assert names["ExxonMobil"]["domain"] == "exxonmobil.com"     # filled from the work email
    assert names["ExxonMobil"]["record_count"] == 3
    assert names["Hess Corporation"]["on_target_list"] == 0     # discovered from inbound
    assert stats["contacts"] == 4 and stats["duplicate_lead_rows_removed"] == 1
    # The gmail contact still lands on General Mills through the company name.
    gm = con.execute("""SELECT a.name FROM contacts c JOIN accounts a USING (account_id)
                        WHERE c.email = 'bo.ng@gmail.com'""").fetchone()[0]
    assert gm == "General Mills"


def test_sample_data_gives_one_account_per_company(con):
    ingest.run(con)
    dedupe.run(con)
    list_rows = con.execute("SELECT COUNT(*) FROM raw_records WHERE source = 'target_list'").fetchone()[0]
    accounts_on_list = con.execute("SELECT COUNT(*) FROM accounts WHERE on_target_list = 1").fetchone()[0]
    assert accounts_on_list == 82           # 90 list rows, 8 of them re-spelled duplicates
    assert list_rows == 90
    dupes = con.execute("SELECT domain, COUNT(*) FROM accounts WHERE domain IS NOT NULL "
                        "GROUP BY domain HAVING COUNT(*) > 1").fetchall()
    assert dupes == []


def test_pipeline_can_rerun_on_existing_database(con):
    from gtm import route, score
    for _ in range(2):
        ingest.run(con)
        dedupe.run(con)
        score.run(con, client=None)
        route.run(con)
    assert con.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 89
