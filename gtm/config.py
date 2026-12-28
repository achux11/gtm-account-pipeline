"""Settings, read from environment variables (see .env.example)."""
import logging
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
OUT_DIR = ROOT / "output"
DB_PATH = Path(os.getenv("GTM_DB_PATH", ROOT / "data" / "gtm.db"))

ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
LLM_CONCURRENCY = int(os.getenv("LLM_CONCURRENCY", "4"))
LLM_MAX_ATTEMPTS = int(os.getenv("LLM_MAX_ATTEMPTS", "3"))

HUBSPOT_TOKEN = os.getenv("HUBSPOT_TOKEN", "")
HUBSPOT_BASE = "https://api.hubapi.com"
HUBSPOT_BATCH = 100

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
# Wikimedia asks every client to identify itself.
USER_AGENT = os.getenv(
    "GTM_USER_AGENT", "gtm-account-pipeline/1.0 (https://github.com/achux11/gtm-account-pipeline) python-httpx")
ENRICH_CONCURRENCY = int(os.getenv("ENRICH_CONCURRENCY", "1"))
# Minimum gap between Wikidata calls, in seconds (Wikimedia asks clients to go slowly).
ENRICH_MIN_INTERVAL = float(os.getenv("ENRICH_MIN_INTERVAL", "0.5"))

FREEMAIL = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "aol.com"}


def setup_logging() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # The HTTP clients log every request at INFO; keep the pipeline's own logs readable.
    for noisy in ("httpx", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
