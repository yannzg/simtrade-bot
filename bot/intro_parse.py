from __future__ import annotations

import re
from dataclasses import dataclass

from .parse import parse_euro_number


@dataclass(frozen=True)
class IntroHints:
    """Structured facts scraped from scenario/presentation intro text."""

    ticker_name: str | None = None
    ticker_code: str | None = None
    market_efficiency: str | None = None  # "efficient" | "inefficient"
    per_ratio: float | None = None
    eps_consensus_eur: float | None = None
    consensus_harvest_mt: float | None = None
    consensus_profit_meur: float | None = None
    wheat_price_grid: tuple[tuple[float, float], ...] = ()
    harvest_qty_grid: tuple[tuple[float, float], ...] = ()
    per_table: tuple[tuple[float, float], ...] = ()
    min_shares_target: int | None = None  # e.g. "détenir au moins 2 000 actions"
    # Notation section (per sim): "performance relative située entre 0 € et X €"
    expected_rel_min_eur: float | None = None
    expected_rel_max_eur: float | None = None
    summary_for_llm: str = ""

    def to_log_dict(self) -> dict:
        """Structured fields for startup JSON logs (omit empty values)."""
        out: dict = {}
        if self.ticker_name:
            out["ticker_name"] = self.ticker_name
        if self.ticker_code:
            out["ticker_code"] = self.ticker_code
        if self.market_efficiency:
            out["market_efficiency"] = self.market_efficiency
        if self.per_ratio is not None:
            out["per_ratio"] = self.per_ratio
        if self.eps_consensus_eur is not None:
            out["eps_consensus_eur"] = self.eps_consensus_eur
        if self.consensus_harvest_mt is not None:
            out["consensus_harvest_mt"] = self.consensus_harvest_mt
        if self.consensus_profit_meur is not None:
            out["consensus_profit_meur"] = self.consensus_profit_meur
        if self.wheat_price_grid:
            out["wheat_price_grid"] = [
                {"wheat_eur_per_t": w, "bdf_eur": p} for w, p in self.wheat_price_grid
            ]
        if self.harvest_qty_grid:
            out["harvest_qty_grid"] = [
                {"harvest_mt": q, "bdf_eur": p} for q, p in self.harvest_qty_grid
            ]
        if self.per_table:
            out["per_table"] = [{"eps_eur": e, "bdf_eur": p} for e, p in self.per_table]
        if self.min_shares_target is not None:
            out["min_shares_target"] = self.min_shares_target
        if self.expected_rel_min_eur is not None:
            out["expected_rel_min_eur"] = self.expected_rel_min_eur
        if self.expected_rel_max_eur is not None:
            out["expected_rel_max_eur"] = self.expected_rel_max_eur
        if self.summary_for_llm:
            out["summary_for_llm"] = self.summary_for_llm
        return out


def parse_expected_relative_performance(text: str) -> tuple[float | None, float | None]:
    """
    SimTrade Notation section (70 pts): relative gain vs do-nothing baseline.

    Example: "entre 0 € et 10 000 €" or "entre 0 € et 30 000 €" depending on scenario.
    """
    t = _normalize_intro(text)
    t = re.sub(r"\*+", "", t)
    m = re.search(
        r"performance\s+relative[^.]{0,160}?entre\s+([0-9][0-9\s]*)\s*€\s+et\s+([0-9][0-9\s]*)\s*€",
        t,
        re.I | re.S,
    )
    if not m:
        return None, None
    lo = parse_euro_number(m.group(1))
    hi = parse_euro_number(m.group(2))
    return lo, hi


def parse_min_shares_target(text: str) -> int | None:
    """Parse 'détenir au moins 2 000 actions' from intro or news."""
    t = _normalize_intro(text)
    m = re.search(
        r"détenir au moins\s+([\d\s\u202f]+)\s+actions",
        t,
        re.I,
    )
    if not m:
        return None
    try:
        return int(re.sub(r"[\s\u202f]", "", m.group(1)))
    except ValueError:
        return None


def _normalize_intro(text: str) -> str:
    return (text or "").replace("\u202f", " ").replace("\xa0", " ")


def _parse_mt(text: str) -> float | None:
    m = re.search(r"(\d+(?:[,.]\d+)?)\s*Mt\b", text, re.I)
    if not m:
        return None
    raw = m.group(1).replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def _euro_cells_from_table_row(line: str) -> list[float]:
    """Extract numeric € values from a markdown table row (skip label column)."""
    parts = [p.strip() for p in line.split("|") if p.strip()]
    if len(parts) < 2:
        return []
    values: list[float] = []
    for cell in parts[1:]:
        if re.search(r"Mt\b", cell, re.I):
            raw = re.search(r"(\d+(?:[,.]\d+)?)", cell)
            if raw:
                values.append(float(raw.group(1).replace(",", ".")))
            continue
        v = parse_euro_number(cell)
        if v is not None:
            values.append(v)
    return values


def _find_table_row(text: str, label_pattern: str) -> str | None:
    """Return the first markdown table row matching label with ≥2 data cells."""
    for line in text.splitlines():
        if "|" not in line:
            continue
        if not re.search(label_pattern, line, re.I):
            continue
        if re.match(r"^\s*\|[\s\-:|]+\|\s*$", line):
            continue
        if len(_euro_cells_from_table_row(line)) >= 2:
            return line
    return None


def _parse_two_row_grid(text: str, row1_pat: str, row2_pat: str) -> tuple[tuple[float, float], ...]:
    row1 = _find_table_row(text, row1_pat)
    row2 = _find_table_row(text, row2_pat)
    if not row1 or not row2:
        return ()
    xs = _euro_cells_from_table_row(row1)
    ys = _euro_cells_from_table_row(row2)
    if not xs or len(xs) != len(ys):
        return ()
    return tuple(zip(xs, ys))


def _parse_ticker(text: str) -> tuple[str | None, str | None]:
    name: str | None = None
    code: str | None = None
    if re.search(r"Blé de France|Ble de France", text, re.I):
        name = "Blé de France"
    m = re.search(r"code\s+bourse\s*:\s*([A-Z]{2,6})\b", text, re.I)
    if m:
        code = m.group(1).upper()
    if code is None:
        m = re.search(r"\b(\d{1,4})\s+actions\s+([A-Z]{2,6})\b", text, re.I)
        if m:
            code = m.group(2).upper()
    return name, code


def _parse_market_efficiency(text: str) -> str | None:
    if re.search(r"marché\s+efficient|marche\s+efficient", text, re.I):
        if re.search(r"marché\s+inefficient|marche\s+inefficient", text, re.I):
            # Both mentioned — prefer title line
            m = re.search(
                r"Cours de blé\s*\(\s*marché\s+(efficient|inefficient)\s*\)",
                text,
                re.I,
            )
            if m:
                return m.group(1).lower()
        return "efficient"
    if re.search(r"marché\s+inefficient|marche\s+inefficient", text, re.I):
        return "inefficient"
    if re.search(r"Un marché est efficient\b", text, re.I):
        return "efficient"
    if re.search(r"Un marché est inefficient\b", text, re.I):
        return "inefficient"
    return None


def _parse_per_ratio(text: str) -> float | None:
    for pat in (
        r"PER[^.]{0,80}?autour de\s+(\d+(?:[,.]\d+)?)",
        r"PER[^.]{0,80}?stable[^.]{0,40}?(\d+(?:[,.]\d+)?)",
        r"PER\s*=\s*[^=]{0,40}?/\s*[^.]{0,40}?(\d+(?:[,.]\d+)?)\s*€",
    ):
        m = re.search(pat, text, re.I | re.S)
        if m:
            try:
                return float(m.group(1).replace(",", "."))
            except ValueError:
                pass
    return None


def _parse_eps_consensus(text: str) -> float | None:
    for pat in (
        r"bénéfice par action[^.]{0,60}?(?:de|autour de|à)\s*(\d+(?:[,.]\d+)?)\s*€",
        r"bénéfice par action[^.]{0,60}?(\d+(?:[,.]\d+)?)\s*euros",
        r"anticipe un bénéfice par action autour de\s+(\d+(?:[,.]\d+)?)",
    ):
        m = re.search(pat, text, re.I | re.S)
        if m:
            try:
                return float(m.group(1).replace(",", "."))
            except ValueError:
                pass
    return None


def _parse_consensus_harvest_mt(text: str) -> float | None:
    for pat in (
        r"récolte[^.\n]{0,100}?(\d+(?:[,.]\d+)?)\s*Mt",
        r"estimée à\s*(\d+(?:[,.]\d+)?)\s*Mt",
        r"(\d+(?:[,.]\d+)?)\s*Mt[^.\n]{0,40}consensus",
        r"consensus[^.\n]{0,80}?récolte[^.\n]{0,60}?(\d+(?:[,.]\d+)?)\s*Mt",
    ):
        m = re.search(pat, text, re.I | re.S)
        if m:
            try:
                return float(m.group(1).replace(",", "."))
            except ValueError:
                pass
    return None


def _parse_consensus_profit_meur(text: str) -> float | None:
    for pat in (
        r"consensus[^.]{0,120}?(\d+(?:[,.]\d+)?)\s*M\s*€",
        r"consensus de marché est de\s+(\d+(?:[,.]\d+)?)\s*millions",
        r"Le consensus de marché est de\s+(\d+(?:[,.]\d+)?)\s*millions",
    ):
        m = re.search(pat, text, re.I | re.S)
        if m:
            try:
                return float(m.group(1).replace(",", "."))
            except ValueError:
                pass
    m = re.search(r"profit[^.]{0,80}?(\d+)\s*M\s*€", text, re.I)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    return None


def _build_summary(hints: IntroHints) -> str:
    parts: list[str] = []
    if hints.ticker_name or hints.ticker_code:
        label = hints.ticker_name or ""
        if hints.ticker_code:
            label = f"{label} ({hints.ticker_code})".strip(" ()") if label else hints.ticker_code
        parts.append(f"Instrument: {label}.")
    if hints.market_efficiency:
        parts.append(f"Market type: {hints.market_efficiency}.")
    if hints.per_ratio is not None:
        parts.append(f"PER model ratio ≈ {hints.per_ratio:g}.")
    if hints.eps_consensus_eur is not None:
        parts.append(f"Consensus EPS ≈ {hints.eps_consensus_eur:g} €.")
    if hints.consensus_harvest_mt is not None:
        parts.append(f"Market consensus wheat harvest ≈ {hints.consensus_harvest_mt:g} Mt.")
    if hints.consensus_profit_meur is not None:
        parts.append(f"Consensus earnings/profit reference ≈ {hints.consensus_profit_meur:g} M€.")
    if hints.wheat_price_grid:
        lo = min(hints.wheat_price_grid, key=lambda x: x[0])
        hi = max(hints.wheat_price_grid, key=lambda x: x[0])
        parts.append(
            f"Wheat→BDF price grid: {len(hints.wheat_price_grid)} points "
            f"({lo[0]:g}–{hi[0]:g} €/t wheat → {lo[1]:g}–{hi[1]:g} € BDF)."
        )
    if hints.harvest_qty_grid:
        lo = min(hints.harvest_qty_grid, key=lambda x: x[0])
        hi = max(hints.harvest_qty_grid, key=lambda x: x[0])
        parts.append(
            f"Harvest→BDF grid: {len(hints.harvest_qty_grid)} points "
            f"({lo[0]:g}–{hi[0]:g} Mt → {lo[1]:g}–{hi[1]:g} € BDF)."
        )
    if hints.per_table:
        parts.append(f"PER table: {len(hints.per_table)} EPS→price mappings.")
    if hints.min_shares_target is not None:
        parts.append(f"Simulation requires holding at least {hints.min_shares_target} shares.")
    if hints.expected_rel_max_eur is not None:
        lo = hints.expected_rel_min_eur if hints.expected_rel_min_eur is not None else 0.0
        hi = hints.expected_rel_max_eur
        parts.append(
            f"Grading (70 pts): relative P&L vs do-nothing expected {lo:g}–{hi:g} €; "
            f"aim for ~{hi:g} € for maximum performance score."
        )
    return " ".join(parts)[:900]


def parse_intro_hints(intro_text: str) -> IntroHints:
    t = _normalize_intro(intro_text)

    ticker_name, ticker_code = _parse_ticker(t)
    market_efficiency = _parse_market_efficiency(t)
    per_ratio = _parse_per_ratio(t)
    eps_consensus = _parse_eps_consensus(t)
    harvest_mt = _parse_consensus_harvest_mt(t)
    profit_meur = _parse_consensus_profit_meur(t)
    min_shares = parse_min_shares_target(t)
    rel_min, rel_max = parse_expected_relative_performance(t)

    wheat_grid = _parse_two_row_grid(
        t,
        r"Prix du blé",
        r"Estimation du prix de l'action BDF|Estimation du prix de l.action BDF",
    )
    harvest_grid = _parse_two_row_grid(
        t,
        r"Quantité de blé",
        r"Cours l'action BDF|Cours de l'action BDF|Cours l.action BDF",
    )
    per_table = _parse_two_row_grid(
        t,
        r"Bénéfice par action|Benefice par action",
        r"Estimation du prix de l'action BDF|Estimation d",
    )

    hints = IntroHints(
        ticker_name=ticker_name,
        ticker_code=ticker_code,
        market_efficiency=market_efficiency,
        per_ratio=per_ratio,
        eps_consensus_eur=eps_consensus,
        consensus_harvest_mt=harvest_mt,
        consensus_profit_meur=profit_meur,
        wheat_price_grid=wheat_grid,
        harvest_qty_grid=harvest_grid,
        per_table=per_table,
    )
    return IntroHints(
        ticker_name=hints.ticker_name,
        ticker_code=hints.ticker_code,
        market_efficiency=hints.market_efficiency,
        per_ratio=hints.per_ratio,
        eps_consensus_eur=hints.eps_consensus_eur,
        consensus_harvest_mt=hints.consensus_harvest_mt,
        consensus_profit_meur=hints.consensus_profit_meur,
        wheat_price_grid=hints.wheat_price_grid,
        harvest_qty_grid=hints.harvest_qty_grid,
        per_table=hints.per_table,
        min_shares_target=min_shares,
        expected_rel_min_eur=rel_min,
        expected_rel_max_eur=rel_max,
        summary_for_llm=_build_summary(
            IntroHints(
                ticker_name=hints.ticker_name,
                ticker_code=hints.ticker_code,
                market_efficiency=hints.market_efficiency,
                per_ratio=hints.per_ratio,
                eps_consensus_eur=hints.eps_consensus_eur,
                consensus_harvest_mt=hints.consensus_harvest_mt,
                consensus_profit_meur=hints.consensus_profit_meur,
                wheat_price_grid=hints.wheat_price_grid,
                harvest_qty_grid=hints.harvest_qty_grid,
                per_table=hints.per_table,
                min_shares_target=min_shares,
                expected_rel_min_eur=rel_min,
                expected_rel_max_eur=rel_max,
            )
        ),
    )


def parse_harvest_mt_from_headline(headline: str) -> float | None:
    low = headline.lower()
    if "récolte" not in low and "recolte" not in low:
        return None
    return _parse_mt(headline)
