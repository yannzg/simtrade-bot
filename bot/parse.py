from __future__ import annotations

import re


# Matches signed numbers including French thousand-separated forms like "1 234,56" or "1.234,56"
_NUM_RE = re.compile(r"[-+]?\s*\d[\d\s]*(?:[.,]\d+)?")


def parse_euro_number(text: str) -> float | None:
    """
    Robust French/European number parser. Handles:
      "10,20"       -> 10.20
      "1 234,56"    -> 1234.56
      "1.234,56"    -> 1234.56   (dot=thousands, comma=decimal)
      "+200.00"     -> 200.0
      "-12,5 €"     -> -12.5
    """
    t = text.replace("\u202f", " ").replace("\xa0", " ")
    m = _NUM_RE.search(t)
    if not m:
        return None
    s = m.group(0).strip()
    # Collapse spaces used as thousand separators (keep sign)
    sign = ""
    body = s
    if body.startswith(("+", "-")):
        sign = body[0]
        body = body[1:].strip()
    body = re.sub(r"\s+", "", body)

    if "," in body and "." in body:
        # Determine which is the decimal separator (the one appearing last)
        if body.rindex(",") > body.rindex("."):
            # French: "1.234,56" -> dot is thousands, comma is decimal
            body = body.replace(".", "").replace(",", ".")
        else:
            # English: "1,234.56" -> comma is thousands, dot is decimal
            body = body.replace(",", "")
    elif "," in body:
        body = body.replace(",", ".")

    try:
        return float(sign + body)
    except ValueError:
        return None


def parse_int(text: str) -> int | None:
    # Accept thousand separators (spaces / NBSP / NNBSP), e.g. "1 000" -> 1000
    cleaned = text.replace("\u202f", " ").replace("\xa0", " ")
    m = re.search(r"\d[\d ]*", cleaned)
    if not m:
        return None
    digits = re.sub(r"\D", "", m.group(0))
    if not digits:
        return None
    return int(digits)
