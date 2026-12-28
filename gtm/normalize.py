"""Cleaning rules for company names, websites and emails."""
import re
import unicodedata

from .config import FREEMAIL

LEGAL_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "llc", "ltd", "limited",
    "plc", "sa", "ag", "se", "nv", "group", "holdings", "the",
}


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def clean_name(name: str | None) -> str:
    """Lowercase words with punctuation and legal suffixes removed: 'The Coca-Cola Co.' -> 'coca cola'."""
    if not name:
        return ""
    text = strip_accents(name).lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    words = [w for w in text.split() if w not in LEGAL_SUFFIXES]
    return " ".join(words)


def name_key(name: str | None) -> str:
    """Spaces removed, so 'Exxon Mobil' and 'ExxonMobil' share a key."""
    return clean_name(name).replace(" ", "")


def clean_domain(value: str | None) -> str:
    """'HTTPS://www.Chevron.com/about' -> 'chevron.com'. Returns '' when empty."""
    if not value:
        return ""
    text = value.strip().lower()
    text = re.sub(r"^[a-z]+://", "", text)
    text = text.split("/")[0].split("?")[0].split(":")[0]
    if text.startswith("www."):
        text = text[4:]
    return text if "." in text else ""


def clean_email(value: str | None) -> str:
    text = (value or "").strip().lower()
    return text if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", text) else ""


def email_domain(email: str) -> str:
    """Company domain from an email, or '' for personal addresses like gmail."""
    domain = email.split("@")[1] if "@" in email else ""
    return "" if domain in FREEMAIL else domain
