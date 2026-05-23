from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse, urlunparse

from playwright.async_api import Browser, Page

from .intro_parse import IntroHints, parse_intro_hints
from .parse import parse_euro_number


@dataclass(frozen=True)
class SimBrief:
    """Context from Trading form + optional scenario/presentation intro."""

    code_scenario: str | None
    id_simulation: str | None
    expected_rel_min_eur: float | None
    expected_rel_max_eur: float | None
    title: str | None
    objective_line: str | None
    intro_source: str | None = None
    intro_url: str | None = None
    intro_hints: IntroHints | None = None

    def llm_context_block(self) -> str:
        parts: list[str] = []
        if self.objective_line:
            parts.append(f"Objective: {self.objective_line}")
        if self.intro_hints:
            if self.intro_hints.ticker_name or self.intro_hints.ticker_code:
                ticker = self.intro_hints.ticker_name or ""
                if self.intro_hints.ticker_code:
                    ticker = (
                        f"{ticker} ({self.intro_hints.ticker_code})".strip()
                        if ticker
                        else self.intro_hints.ticker_code
                    )
                parts.append(f"Ticker: {ticker}")
            if self.intro_hints.market_efficiency:
                parts.append(f"Market: {self.intro_hints.market_efficiency}")
            if self.intro_hints.summary_for_llm:
                parts.append(self.intro_hints.summary_for_llm)
        return "\n".join(parts)


def parse_expected_relative_performance(text: str) -> tuple[float | None, float | None]:
    """
    SimTrade intros often say:
      "performance relative située entre 0 € et 10 000 €"
      "entre 0 € et 30 000 €"
    """
    t = text.replace("\u202f", " ").replace("\xa0", " ")
    m = re.search(
        r"performance\s+relative[^.]{0,120}?entre\s+([0-9][0-9\s]*)\s*€\s+et\s+([0-9][0-9\s]*)\s*€",
        t,
        re.I | re.S,
    )
    if not m:
        return None, None
    lo = parse_euro_number(m.group(1))
    hi = parse_euro_number(m.group(2))
    return lo, hi


async def read_trading_form_meta(page: Page) -> dict[str, str]:
    """Read hidden order-form fields (stable on Trading)."""
    from .page import _best_root

    root = await _best_root(page)
    try:
        return await root.evaluate(
            """() => {
                const pick = (name) => document.querySelector(`[name='${name}']`)?.value ?? "";
                return {
                    codeScenario: pick("codeScenario"),
                    idSimulation: pick("idSimulation"),
                    codeValeur: pick("codeValeur"),
                    montant_cash_disponible: pick("montant_cash_disponible"),
                    nb_titres_disponibles: pick("nb_titres_disponibles"),
                };
            }"""
        )
    except Exception:
        return {}


def _origin_from_page_url(page_url: str) -> str | None:
    try:
        p = urlparse(page_url)
        if not p.scheme or not p.netloc:
            return None
        return urlunparse((p.scheme, p.netloc, "", "", "", ""))
    except Exception:
        return None


def _extract_id_simulation(page_url: str, meta: dict[str, str]) -> str | None:
    from_form = (meta.get("idSimulation") or "").strip()
    if from_form:
        return from_form
    try:
        qs = parse_qs(urlparse(page_url).query)
        if "idSimulation" in qs and qs["idSimulation"]:
            return str(qs["idSimulation"][0]).strip()
    except Exception:
        pass
    m = re.search(r"idSimulation=(\d+)", page_url)
    return m.group(1) if m else None


def _scenario_url_for_id(page_url: str, id_simulation: str) -> str | None:
    """Active-run instructions: mirrors Trading ?idSimulation=…"""
    origin = _origin_from_page_url(page_url)
    if not origin or not id_simulation:
        return None
    return (
        origin
        + "/SIMTRADE/J/site/simulations/simulations_scenario.php?idSimulation="
        + id_simulation
    )


def _presentation_url_for_code(page_url: str, code: str) -> str | None:
    try:
        origin = _origin_from_page_url(page_url)
        if not origin:
            return None
        n = "A" if code.upper().startswith("ASMB") else "S"
        return (
            origin
            + "/SIMTRADE/J/site/simulations/simulations_presentation.php?n="
            + n
            + "&c="
            + code
        )
    except Exception:
        return None


async def _fetch_intro_text(browser: Browser, intro_url: str) -> str:
    """Open intro/scenario in a side tab so the user's Trading tab stays put."""
    ctx = browser.contexts[0] if browser.contexts else None
    if ctx is None:
        return ""
    tab = await ctx.new_page()
    try:
        await tab.goto(intro_url, wait_until="domcontentloaded", timeout=20_000)
        await tab.wait_for_timeout(600)
        return await tab.locator("body").inner_text(timeout=12_000)
    except Exception:
        return ""
    finally:
        await tab.close()


async def load_sim_brief(browser: Browser, page: Page, *, read_intro: bool) -> SimBrief:
    meta = await read_trading_form_meta(page)
    code = (meta.get("codeScenario") or "").strip() or None
    id_sim = _extract_id_simulation(page.url, meta)

    rel_min: float | None = None
    rel_max: float | None = None
    title: str | None = None
    objective: str | None = None
    intro_source: str | None = None
    intro_url: str | None = None

    intro_text = ""
    if read_intro:
        scenario_url = _scenario_url_for_id(page.url, id_sim) if id_sim else None
        pres_url = _presentation_url_for_code(page.url, code) if code else None

        if scenario_url:
            intro_text = await _fetch_intro_text(browser, scenario_url)
            if intro_text.strip():
                intro_source, intro_url = "scenario", scenario_url
        if not intro_text.strip() and pres_url:
            intro_text = await _fetch_intro_text(browser, pres_url)
            if intro_text.strip():
                intro_source, intro_url = "presentation", pres_url

    if intro_text:
        rel_min, rel_max = parse_expected_relative_performance(intro_text)
        tm = re.search(r"Simulation\s+([^\n]+)", intro_text, re.I)
        if tm:
            title = tm.group(1).strip()[:120]
        om = re.search(
            r"Votre objectif dans cette simulation est de\s+(.+?)\.",
            intro_text,
            re.I | re.S,
        )
        if om:
            objective = om.group(1).strip()[:200]

    hints = parse_intro_hints(intro_text) if intro_text.strip() else None

    return SimBrief(
        code_scenario=code,
        id_simulation=id_sim,
        expected_rel_min_eur=rel_min,
        expected_rel_max_eur=rel_max,
        title=title,
        objective_line=objective,
        intro_source=intro_source,
        intro_url=intro_url,
        intro_hints=hints,
    )


def portfolio_value(cash: float, pos: int, price: float) -> float:
    return float(cash) + int(pos) * float(price)


def relative_performance_eur(
    snap_cash: float,
    snap_pos: int,
    price: float,
    baseline_cash: float,
    baseline_pos: int,
) -> float:
    actual = portfolio_value(snap_cash, snap_pos, price)
    base = portfolio_value(baseline_cash, baseline_pos, price)
    return actual - base


def apply_min_shares_guard(
    decision,
    *,
    position_qty: int | None,
    min_shares_target: int | None,
):
    """Block sells that would miss a 'hold at least N shares' simulation objective."""
    from .strategy import Decision

    if min_shares_target is None or position_qty is None:
        return decision
    if decision.side == "sell" and decision.qty > 0:
        after = int(position_qty) - int(decision.qty)
        if after < min_shares_target:
            return Decision(
                "hold",
                reason=(
                    f"min_shares guard: need ≥{min_shares_target} shares "
                    f"(would be {after})"
                ),
            )
    return decision


def apply_rel_perf_guard(
    decision,
    *,
    rel_perf_eur: float | None,
    soft_cap_eur: float,
    floor_eur: float,
):
    """
    Relative performance is the grade driver: avoid risky adds when already
    far ahead of the do-nothing baseline; allow news sells when underwater.
    """
    from .strategy import Decision

    if rel_perf_eur is None:
        return decision
    if decision.side == "buy" and rel_perf_eur >= soft_cap_eur:
        return Decision(
            "hold",
            reason=f"rel_perf guard: +{rel_perf_eur:.0f}€ vs baseline (cap {soft_cap_eur:.0f})",
        )
    if decision.side == "sell" and rel_perf_eur <= floor_eur:
        return Decision(
            "hold",
            reason=f"rel_perf guard: {rel_perf_eur:.0f}€ already weak vs baseline",
        )
    return decision
