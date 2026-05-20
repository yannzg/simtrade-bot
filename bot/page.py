from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

from typing import Any

from playwright.async_api import Locator, Page

from .parse import parse_euro_number, parse_int


@dataclass(frozen=True)
class MarketSnapshot:
    last_price: float | None
    gain_eur: float | None
    cash_eur: float | None
    titles_qty: int | None  # shares currently held
    best_bid: float | None
    best_ask: float | None
    recent_prices: list[float]  # index 0 = most recent transaction


@dataclass(frozen=True)
class NewsTickerSnapshot:
    """Visible scrolling headlines under the Marché bar on Trading."""

    items: tuple[str, ...]  # normalized lines from <li> nodes (may be 1–3 at a time)
    visible_text: str  # joined text of #ticker01 (for change detection)
    fingerprint: str  # stable hash of visible_text


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


_TICKER_LI_SKIP = frozenset({"*", "* *", "* * *"})


def _clean_ticker_line(raw: str) -> str | None:
    t = _normalize(raw.replace("\xa0", " ").replace("\u202f", " "))
    if not t:
        return None
    # Separator bullets (red asterisks in the marquee)
    if re.fullmatch(r"\*+\s*", t):
        return None
    if t in _TICKER_LI_SKIP:
        return None
    return t


async def read_news_ticker(page: Page) -> NewsTickerSnapshot:
    """
    Read the SimTrade news marquee on the Trading page.

    DOM (confirmed): #simulation_bandeau_Defilant > #ticker01.newsticker > li
    Only a few <li> are mounted at once; the bot should poll and accumulate
    changes across the run (see fingerprint).
    """
    items: list[str] = []
    visible_text = ""

    async def _read_scope(scope: Any) -> bool:
        nonlocal items, visible_text
        band = scope.locator("#simulation_bandeau_Defilant").first
        ticker = scope.locator("#ticker01.newsticker, ul#ticker01").first
        target = ticker if await ticker.count() else band
        if not await target.count():
            return False
        try:
            visible_text = _normalize(await target.inner_text(timeout=800))
        except Exception:
            visible_text = ""
        try:
            lis = target.locator("li")
            n = await lis.count()
            for i in range(n):
                try:
                    line = _clean_ticker_line(await lis.nth(i).inner_text(timeout=400))
                except Exception:
                    line = None
                if line:
                    items.append(line)
        except Exception:
            pass
        return bool(visible_text or items)

    # Ticker is often in the top chrome outside the trading iframe.
    for scope in (page, await _best_root(page)):
        if await _read_scope(scope):
            break

    if not items and visible_text:
        # Fallback: split on red-bullet separators if <li> parse failed
        chunks = re.split(r"\s*\*\s*", visible_text)
        for c in chunks:
            line = _clean_ticker_line(c)
            if line:
                items.append(line)

    joined = visible_text or " | ".join(items)
    fingerprint = str(hash(joined))
    return NewsTickerSnapshot(
        items=tuple(items),
        visible_text=joined,
        fingerprint=fingerprint,
    )


async def _find_table_near_text(root: Any, pattern: re.Pattern[str]) -> Locator | None:
    """
    Find a table near a heading/label matching pattern by walking up the DOM.
    Works for both Page and Frame roots.
    """
    try:
        heading = root.get_by_text(pattern).first
        if not await heading.count():
            return None
        node = heading.locator("..")
        for _ in range(6):
            tbl = node.locator("table").first
            if await tbl.count():
                return tbl
            node = node.locator("..")
    except Exception:
        return None
    return None


async def _table_rows_text(table: Locator, max_rows: int) -> list[list[str]]:
    rows = table.locator("tr")
    n = await rows.count()
    out: list[list[str]] = []
    for i in range(min(n, max_rows)):
        cells = rows.nth(i).locator("th,td")
        cn = await cells.count()
        out.append([_normalize(await cells.nth(j).inner_text()) for j in range(cn)])
    return out


def _find_col(header: list[str], *keywords: str) -> int | None:
    """Return index of first header cell that contains any of the given keywords (case-insensitive)."""
    for i, cell in enumerate(header):
        for kw in keywords:
            if kw.lower() in cell.lower():
                return i
    return None


async def _safe_table(section: Locator) -> list[list[str]]:
    """Return parsed table rows from a section locator, or [] on any error."""
    try:
        tbl = section.locator("table").first
        if not await tbl.count():
            return []
        return await _table_rows_text(tbl, 15)
    except Exception:
        return []


_TRADING_KEYS = (
    "Passer un ordre",
    "Carnet d'ordres",
    "Dernières transactions",
    "Cash disponible",
    "Titres disponibles",
)

# Known path for SimTrade's trading page (derived from observed analyse URL pattern)
_TRADING_PATH = "/SIMTRADE/J/site/simulations/simulations_trading.php"


async def _page_has_trading_ui(page: Page) -> bool:
    try:
        txt = await page.locator("body").inner_text(timeout=800)
        if any(k in txt for k in _TRADING_KEYS):
            return True
    except Exception:
        pass
    for f in page.frames:
        try:
            txt = await f.locator("body").inner_text(timeout=500)
            if any(k in txt for k in _TRADING_KEYS):
                return True
        except Exception:
            continue
    return False


async def ensure_on_trading_page(page: Page) -> bool:
    """
    Navigate to the trading page if not already there.
    Returns True if the trading UI is now visible.
    """
    if await _page_has_trading_ui(page):
        return True

    # Try clicking a "Trading" nav link first (avoids full page reload)
    for label in (re.compile(r"\bTrading\b", re.I), re.compile(r"Passer un ordre", re.I)):
        try:
            await page.get_by_text(label).first.click(timeout=1000)
            await page.wait_for_timeout(800)
            if await _page_has_trading_ui(page):
                print("[nav] Reached trading page via nav click")
                return True
        except Exception:
            pass

    def _origin(u: str) -> str | None:
        try:
            p = urlparse(u)
            if not p.scheme or not p.netloc:
                return None
            return urlunparse((p.scheme, p.netloc, "", "", "", ""))
        except Exception:
            return None

    def _extract_id_sim(u: str) -> str | None:
        try:
            p = urlparse(u)
            qs = parse_qs(p.query)
            if "idSimulation" in qs and qs["idSimulation"]:
                return str(qs["idSimulation"][0])
        except Exception:
            pass
        m = re.search(r"idSimulation=(\d+)", u)
        return m.group(1) if m else None

    # Prefer the exact Trading link in the left menu (contains idSimulation=XXXX).
    try:
        link = page.locator("a[href*='simulations_trading.php'][href*='idSimulation=']").first
        if await link.count():
            href = await link.get_attribute("href")
            if href:
                trading_url = href if href.startswith("http") else urljoin(page.url, href)
                print(f"[nav] Navigating to trading page via href: {trading_url}")
                await page.goto(trading_url, wait_until="domcontentloaded")
                await page.wait_for_timeout(800)
                if await _page_has_trading_ui(page):
                    print("[nav] Trading page loaded OK (href)")
                    return True
    except Exception:
        pass

    # Fall back to direct URL navigation, but preserve idSimulation if we can.
    try:
        origin = _origin(page.url)
        id_sim = _extract_id_sim(page.url)
        if origin:
            trading_url = origin + _TRADING_PATH
            if id_sim:
                trading_url = trading_url + f"?idSimulation={id_sim}"
            print(f"[nav] Navigating to trading page: {trading_url}")
            await page.goto(trading_url, wait_until="domcontentloaded")
            await page.wait_for_timeout(800)
            if await _page_has_trading_ui(page):
                print("[nav] Trading page loaded OK (direct)")
                return True
    except Exception as e:
        print(f"[nav] goto failed: {e}")

    print("[nav] WARN: could not reach trading page")
    return False


async def get_trading_url(page: Page) -> str | None:
    """
    Return an absolute trading URL including idSimulation=... if discoverable.
    This is the most stable way to keep the bot on the Trading screen.
    """
    # 1) Prefer the exact left-nav link.
    try:
        link = page.locator("a[href*='simulations_trading.php'][href*='idSimulation=']").first
        if await link.count():
            href = await link.get_attribute("href")
            if href:
                return href if href.startswith("http") else urljoin(page.url, href)
    except Exception:
        pass

    # 2) Build from current origin + extracted idSimulation.
    try:
        p = urlparse(page.url)
        if not p.scheme or not p.netloc:
            return None
        origin = urlunparse((p.scheme, p.netloc, "", "", "", ""))
        qs = parse_qs(p.query)
        id_sim = None
        if "idSimulation" in qs and qs["idSimulation"]:
            id_sim = str(qs["idSimulation"][0])
        else:
            m = re.search(r"idSimulation=(\d+)", page.url)
            id_sim = m.group(1) if m else None
        if not id_sim:
            return None
        return origin + _TRADING_PATH + f"?idSimulation={id_sim}"
    except Exception:
        return None


async def _page_trading_score(page: Page) -> int:
    """Higher = better active Trading tab. Rejects Analyse/DevTools."""
    try:
        url = (page.url or "").lower()
    except Exception:
        url = ""
    if url.startswith("devtools:") or "analyse.php" in url:
        return 0
    score = 1
    if "simulations_trading.php" in url:
        score += 20
    try:
        snap = await read_snapshot(page)
        if snap.cash_eur is not None and snap.titles_qty is not None:
            score += 100
        if snap.recent_prices:
            score += 10
        if snap.best_bid and snap.best_ask:
            score += 5
    except Exception:
        pass
    return score


async def pick_best_trading_page(browser: Any, fallback: Page) -> Page:
    """Pick the open tab that is actually on a live Trading UI."""
    best = fallback
    best_score = -1
    for ctx in browser.contexts:
        for p in ctx.pages:
            sc = await _page_trading_score(p)
            if sc > best_score:
                best_score = sc
                best = p
    if best_score > 0:
        try:
            print(f"[nav] Using tab score={best_score} url={best.url}")
        except Exception:
            pass
    return best


async def _best_root(page: Page) -> Any:
    """
    Return a locator-capable root (Page or Frame) that contains the trading UI.
    SimTrade sometimes renders inside an iframe.
    """
    try:
        txt = await page.locator("body").inner_text(timeout=800)
        if any(k in txt for k in _TRADING_KEYS):
            return page
    except Exception:
        pass

    for f in page.frames:
        try:
            txt = await f.locator("body").inner_text(timeout=500)
        except Exception:
            continue
        if any(k in txt for k in _TRADING_KEYS):
            return f

    return page


async def read_snapshot(page: Page, *, max_recent_trades: int = 20) -> MarketSnapshot:
    root = await _best_root(page)
    body_text = _normalize(await root.locator("body").inner_text())
    # Some key info (e.g. Gain) can be outside the iframe; also read full page text.
    try:
        full_text = _normalize(await page.locator("body").inner_text(timeout=800))
    except Exception:
        full_text = body_text

    # --- Last price ---
    last_price: float | None = None
    try:
        m = re.search(r"Dernier cours\s*[:\-]\s*([0-9][0-9\s\u202f\u00a0]*(?:[.,][0-9]+)?)", body_text, re.I)
        if m:
            last_price = parse_euro_number(m.group(1))
    except Exception:
        pass

    # --- Gain ---
    gain_eur: float | None = None
    try:
        # Prefer full page text since "Gain" often lives in the top bar.
        gm = re.search(r"\bGain\b\s*[:\-]\s*([-+]?\s*[0-9][0-9\s\u202f\u00a0]*(?:[.,][0-9]+)?)", full_text, re.I)
        if gm:
            gain_eur = parse_euro_number(gm.group(1))
    except Exception:
        pass

    # --- Cash ---
    cash_eur: float | None = None
    try:
        cm = re.search(
            r"Cash disponible\s*[:\-]\s*([0-9][0-9\s\u202f\u00a0]*(?:[.,][0-9]+)?)",
            body_text, re.I,
        )
        if cm:
            cash_eur = parse_euro_number(cm.group(1))
    except Exception:
        pass

    # --- Titles held ---
    titles_qty: int | None = None
    try:
        tm = re.search(r"Titres disponibles\s*[:\-]\s*([0-9][0-9\s\u202f\u00a0]*)", body_text, re.I)
        if tm:
            titles_qty = parse_int(tm.group(1))
    except Exception:
        pass

    # --- Order book (Carnet d'ordres) ---
    best_bid: float | None = None
    best_ask: float | None = None
    try:
        tbl = await _find_table_near_text(root, re.compile(r"Carnet d.?ordres", re.I))
        rows = await _table_rows_text(tbl, 15) if tbl is not None else []
        if len(rows) >= 2:
            header = rows[0]
            bid_idx = _find_col(header, "Achat", "Bid", "Acheteur")
            ask_idx = _find_col(header, "Vente", "Ask", "Vendeur")
            if bid_idx is not None and ask_idx is not None:
                first_data = rows[1]
                if bid_idx < len(first_data):
                    best_bid = parse_euro_number(first_data[bid_idx])
                if ask_idx < len(first_data):
                    best_ask = parse_euro_number(first_data[ask_idx])
    except Exception:
        pass

    # --- Recent transactions (Dernières transactions) ---
    recent_prices: list[float] = []
    try:
        tbl = await _find_table_near_text(root, re.compile(r"Derni[eè]res transactions", re.I))
        rows = await _table_rows_text(tbl, max_recent_trades + 3) if tbl is not None else []
        if rows:
            header = rows[0]
            cours_idx = _find_col(header, "Cours", "Prix", "Price")
            if cours_idx is not None:
                for r in rows[1 : max_recent_trades + 1]:
                    if cours_idx < len(r):
                        p = parse_euro_number(r[cours_idx])
                        if p is not None and p > 0:
                            recent_prices.append(p)
    except Exception:
        pass

    return MarketSnapshot(
        last_price=last_price,
        gain_eur=gain_eur,
        cash_eur=cash_eur,
        titles_qty=titles_qty,
        best_bid=best_bid,
        best_ask=best_ask,
        recent_prices=recent_prices,
    )


async def _fill_input(inp: Locator, value: str) -> bool:
    """Fill an input reliably, firing the events frameworks need to react."""
    try:
        await inp.wait_for(state="visible", timeout=1500)
        await inp.scroll_into_view_if_needed()
        await inp.click(timeout=800)
        await inp.press("Control+a")
        await inp.fill(value)
        await inp.dispatch_event("input")
        await inp.dispatch_event("change")
        try:
            v = await inp.input_value()
            if v.strip() == value.strip():
                return True
        except Exception:
            return True
        # Fallback: key-by-key typing (guaranteed to trigger all events)
        await inp.press("Control+a")
        await inp.press("Delete")
        await inp.press_sequentially(value, delay=40)
        await inp.dispatch_event("input")
        await inp.dispatch_event("change")
        return True
    except Exception as e:
        print(f"[fill_input] error filling '{value}': {e}")
        return False


async def _click_submit(btn: Locator, *, label: str) -> bool:
    """
    Click a submit-like control robustly.
    SimTrade uses <input type='submit' value='Acheter/Vendre'> which can be finicky
    if the page auto-scrolls or overlays are present.
    """
    try:
        await btn.wait_for(state="visible", timeout=2500)
    except Exception as e:
        print(f"[click_submit] {label}: not visible: {e}")
        return False
    try:
        await btn.scroll_into_view_if_needed()
    except Exception:
        pass
    # 1) Normal click
    try:
        # SimTrade's onclick often triggers async work; avoid Playwright waiting for navigation.
        await btn.click(timeout=8000, no_wait_after=True)
        return True
    except Exception as e:
        print(f"[click_submit] {label}: normal click failed: {e}")
    # 2) Force click (bypass hit-target issues)
    try:
        await btn.click(timeout=8000, force=True, no_wait_after=True)
        return True
    except Exception as e:
        print(f"[click_submit] {label}: force click failed: {e}")
    # 3) DOM click as last resort
    try:
        await btn.evaluate("el => el.click()")
        return True
    except Exception as e:
        print(f"[click_submit] {label}: DOM click failed: {e}")
        return False


async def _fill_money_field(
    root: Any,
    *,
    value_eur: float,
    candidate_names: tuple[str, ...],
    label_patterns: tuple[re.Pattern[str], ...],
) -> bool:
    """
    Fill a money input for fields like "Limite" or "Seuil".
    We try name=... first (stable), then fall back to finding a nearby label row.
    """
    value_str = f"{value_eur:.2f}".replace(".", ",")

    # 1) By known field names (fast + stable)
    for name in candidate_names:
        try:
            inp = root.locator(f"[name='{name}']").first
            if await inp.count():
                return await _fill_input(inp, value_str)
        except Exception:
            continue

    # 2) By a nearby label (works when SimTrade changes field names)
    for pat in label_patterns:
        try:
            # Most often rendered in a table row
            row = root.locator("tr").filter(has_text=pat).first
            if await row.count():
                inp = row.locator("input").first
                if await inp.count():
                    return await _fill_input(inp, value_str)
        except Exception:
            pass
        try:
            # Fallback: walk up from the label text node
            label_node = root.get_by_text(pat).first
            if await label_node.count():
                node = label_node.locator("..")
                for _ in range(5):
                    inp = node.locator("input").first
                    if await inp.count():
                        return await _fill_input(inp, value_str)
                    node = node.locator("..")
        except Exception:
            continue

    return False


async def place_order(
    page: Page,
    *,
    side: str,  # "buy" | "sell"
    qty: int,
    order_type: str = "MAR",
    trigger_price: float | None = None,  # ASD/APD "Seuil"
    limit_price: float | None = None,
    dry_run: bool = True,
) -> None:
    if qty <= 0:
        return

    await ensure_on_trading_page(page)
    root = await _best_root(page)

    order_type_upper = order_type.upper()
    btn_value = "Acheter" if side.lower() == "buy" else "Vendre"
    # SimTrade may use a single "Acheter/Vendre" button for both sides
    btn_value_alt = "Acheter/Vendre"

    # Step 1: Select order type — let the page's JS update the form before we fill fields.
    try:
        type_sel = root.locator("[name='type_ordre']").first
        if await type_sel.count():
            opt_value = await root.evaluate(
                """(target) => {
                    const sel = document.querySelector("[name='type_ordre']");
                    if (!sel) return null;
                    for (let opt of sel.options) {
                        if (opt.text.toUpperCase().includes(target)) return opt.value;
                    }
                    return null;
                }""",
                f"({order_type_upper})",
            )
            if opt_value is not None:
                await type_sel.select_option(value=str(opt_value))
            else:
                print(f"[place_order] WARN: no option matching ({order_type_upper})")
        else:
            print("[place_order] WARN: type_ordre select not found")
    except Exception as e:
        print(f"[place_order] type select error: {e}")

    # Wait for the page's JS to show/hide the price field after type change.
    await page.wait_for_timeout(450)

    # Step 2: Fill quantity
    try:
        qty_inp = root.locator("[name='qte_ordre']").first
        if await qty_inp.count():
            await _fill_input(qty_inp, str(qty))
        else:
            print("[place_order] WARN: qte_ordre not found")
            return
    except Exception as e:
        print(f"[place_order] qty fill error: {e}")
        return

    # Step 3: Fill limit price if LIM
    if order_type_upper in ("LIM", "APD") and limit_price is not None:
        ok = await _fill_money_field(
            root,
            value_eur=limit_price,
            candidate_names=("montant_ordre", "limite_ordre", "cours_ordre", "limite", "limit"),
            label_patterns=(re.compile(r"\bLimite\b", re.I),),
        )
        if not ok:
            print(f"[place_order] WARN: could not fill 'Limite' for {order_type_upper} order")

    # Step 3b: Fill trigger ("Seuil") for stop orders
    if order_type_upper in ("ASD", "APD") and trigger_price is not None:
        ok = await _fill_money_field(
            root,
            value_eur=trigger_price,
            candidate_names=("seuil_ordre", "seuil_declenchement", "seuil", "stop_ordre", "trigger"),
            label_patterns=(re.compile(r"\bSeuil\b", re.I), re.compile(r"d[ée]clenchement", re.I)),
        )
        if not ok:
            print(f"[place_order] WARN: could not fill 'Seuil' for {order_type_upper} order")

    if dry_run:
        print(
            f"[place_order] dry_run: would {side} qty={qty} type={order_type} "
            f"seuil={trigger_price} limit={limit_price}"
        )
        return

    # Step 4: Submit — try specific button, then "Acheter/Vendre" fallback, then form.submit
    btn = root.locator(f"input[type='submit'][value='{btn_value}']").first
    clicked = await _click_submit(btn, label=f"{side}/{btn_value}")
    if not clicked:
        # Try the combined "Acheter/Vendre" button that SimTrade sometimes uses
        btn_av = root.locator(f"input[type='submit'][value='{btn_value_alt}']").first
        clicked = await _click_submit(btn_av, label=f"{side}/{btn_value_alt}")
    if not clicked:
        # Last resort: JS click through all candidate buttons
        submitted = await root.evaluate(
            """([v1, v2]) => {
                for (const v of [v1, v2]) {
                    const btn = document.querySelector("input[type='submit'][value='" + v + "']");
                    if (btn) { btn.click(); return "js-btn:" + v; }
                }
                // Absolute last resort — form.submit() loses button value
                const form = document.querySelector("form");
                if (form) { form.submit(); return "form.submit"; }
                return null;
            }""",
            [btn_value, btn_value_alt],
        )
        print(f"[place_order] JS fallback: {submitted}")
        if not submitted:
            print(f"[place_order] ERROR: all submit methods failed")
            return

    # Give the site time to process. Some flows show a JS alert; run.py auto-accepts dialogs.
    await page.wait_for_timeout(1500)
    print(
        f"[place_order] submitted {side} qty={qty} type={order_type} "
        f"seuil={trigger_price} limit={limit_price}"
    )
