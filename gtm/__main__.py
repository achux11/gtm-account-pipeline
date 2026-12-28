"""Command line: python -m gtm <stage> [<stage> ...]

Stages run in this order: ingest dedupe enrich score route sync briefs
  python -m gtm all        run every stage
  python -m gtm report     print the run summary
"""
import json
import sys

from . import briefs, config, db, dedupe, enrich, hubspot, ingest, report, route, score

STAGES = {
    "ingest": ingest.run, "dedupe": dedupe.run, "enrich": enrich.run, "score": score.run,
    "route": route.run, "sync": hubspot.run, "briefs": briefs.run,
}


def main(argv: list[str]) -> int:
    config.setup_logging()
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    stages = list(STAGES) if argv == ["all"] else argv
    con = db.connect()
    for name in stages:
        if name == "report":
            print(json.dumps(report.summary(con), indent=2))
            continue
        if name not in STAGES:
            print(f"unknown stage: {name}\n{__doc__}")
            return 2
        STAGES[name](con)
    if argv == ["all"]:
        print(json.dumps(report.summary(con), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
