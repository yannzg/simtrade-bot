from __future__ import annotations

import re

from playwright.async_api import Page

from .page import _page_has_trading_ui, ensure_on_trading_page

_START_LABELS = (
    re.compile(r"lancer\s+la\s+simulation", re.I),
    re.compile(r"start\s+simulation", re.I),
)


async def start_simulation_from_presentation(
    page: Page,
    *,
    wait_timeout_ms: int = 45_000,
) -> bool:
    """
    From presentation/scenario page, click *Lancer la simulation* and wait for Trading UI.

    Manual launch remains the default; enable via config.auto_start_simulation.
    """
    if await _page_has_trading_ui(page):
        return True

    url = page.url or ""
    on_launch_page = (
        "simulations_presentation.php" in url
        or "simulations_scenario.php" in url
        or "certificat" in url.lower()
    )
    if not on_launch_page:
        print("[nav] auto_start: not on presentation/scenario — skipping launch click")
        return await ensure_on_trading_page(page)

    clicked = False
    for pattern in _START_LABELS:
        try:
            btn = page.get_by_role("button", name=pattern).first
            if await btn.count():
                await btn.click(timeout=3000)
                clicked = True
                print("[nav] auto_start: clicked start button (role=button)")
                break
        except Exception:
            pass
        try:
            link = page.get_by_role("link", name=pattern).first
            if await link.count():
                await link.click(timeout=3000)
                clicked = True
                print("[nav] auto_start: clicked start link")
                break
        except Exception:
            pass
        try:
            loc = page.get_by_text(pattern).first
            if await loc.count():
                await loc.click(timeout=3000)
                clicked = True
                print("[nav] auto_start: clicked start text match")
                break
        except Exception:
            pass

    if not clicked:
        print("[nav] auto_start: WARN — could not find Lancer la simulation button")
        return await ensure_on_trading_page(page)

    elapsed = 0
    step_ms = 800
    while elapsed < wait_timeout_ms:
        await page.wait_for_timeout(step_ms)
        elapsed += step_ms
        if await _page_has_trading_ui(page):
            print("[nav] auto_start: Trading UI visible")
            return True

    print("[nav] auto_start: timed out waiting for Trading UI")
    return await ensure_on_trading_page(page)
