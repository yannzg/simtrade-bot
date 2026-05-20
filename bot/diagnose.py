from __future__ import annotations

import asyncio
import json
from pathlib import Path
from time import time

from playwright.async_api import BrowserContext, Page, async_playwright

from .config import load_config
from .page import pick_best_trading_page, read_news_ticker, read_snapshot


async def _dump_pages(context: BrowserContext, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = list(context.pages)
    print(f"pages={len(pages)}")
    for i, p in enumerate(pages):
        try:
            title = await p.title()
        except Exception:
            title = "<title unavailable>"
        try:
            url = p.url
        except Exception:
            url = "<url unavailable>"
        print(f"[{i}] title={title!r} url={url!r}")
        try:
            await p.screenshot(path=str(out_dir / f"page_{i}.png"), full_page=True)
        except Exception:
            pass


async def _all_contexts_and_pages(browser) -> list[tuple[int, int, BrowserContext, Page]]:
    out: list[tuple[int, int, BrowserContext, Page]] = []
    contexts = list(browser.contexts)
    for ci, ctx in enumerate(contexts):
        for pi, p in enumerate(list(ctx.pages)):
            out.append((ci, pi, ctx, p))
    return out


async def _page_has_trading_text(p: Page) -> bool:
    keys = ("Passer un ordre", "Carnet d'ordres", "Dernières transactions", "Cash disponible", "Tous les ordres")
    try:
        body = await p.locator("body").inner_text(timeout=1200)
        if any(k in body for k in keys):
            return True
    except Exception:
        pass

    # Also check iframes (common on SimTrade)
    try:
        for f in p.frames:
            try:
                txt = await f.locator("body").inner_text(timeout=500)
            except Exception:
                continue
            if any(k in txt for k in keys):
                return True
    except Exception:
        pass

    return False


async def main() -> None:
    cfg_path = Path("config.json")
    if not cfg_path.exists():
        raise SystemExit("Missing config.json. Copy config.example.json -> config.json and edit it.")
    cfg = load_config(cfg_path)

    async with async_playwright() as pw:
        if cfg.use_existing_chrome:
            try:
                browser = await pw.chromium.connect_over_cdp(cfg.cdp_url)
            except Exception as e:
                raise SystemExit(
                    "Could not connect to Chrome on "
                    f"{cfg.cdp_url!r} ({e}).\n\n"
                    "Start Chrome first (from the project root):\n"
                    '  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \\\n'
                    "    --remote-debugging-port=9222 \\\n"
                    '    --user-data-dir="$PWD/.chrome-profile"\n\n'
                    "Then log in, open a running simulation on the Trading page, and re-run:\n"
                    "  python -m bot.diagnose\n\n"
                    "See docs/PROCESS.md for details."
                ) from e
            # Don't assume the first context/page is the one with the simulator.
            context = browser.contexts[0] if browser.contexts else await browser.new_context()
            page = context.pages[0] if context.pages else await context.new_page()
        else:
            browser = await pw.chromium.launch(headless=cfg.headless, slow_mo=cfg.slow_mo_ms)
            context = await browser.new_context()
            page = await context.new_page()

        out_dir = Path("artifacts") / f"diagnose_{int(time())}"
        out_dir.mkdir(parents=True, exist_ok=True)

        if not cfg.use_existing_chrome:
            await page.goto(cfg.url, wait_until="domcontentloaded")
            try:
                await page.wait_for_load_state("networkidle", timeout=15_000)
            except Exception:
                pass
            await page.wait_for_timeout(800)
            await _dump_pages(context, out_dir)
            chosen = page
        else:
            # Dump all contexts/pages (CDP can have multiple).
            caps = await _all_contexts_and_pages(browser)
            print(f"contexts={len(browser.contexts)}")
            for ci, pi, ctx, p in caps:
                try:
                    title = await p.title()
                except Exception:
                    title = "<title unavailable>"
                url = getattr(p, "url", "<url unavailable>")
                print(f"[ctx={ci} page={pi}] title={title!r} url={url!r}")
                try:
                    await p.screenshot(path=str(out_dir / f"ctx{ci}_page{pi}.png"), full_page=True)
                except Exception:
                    pass

            chosen = await pick_best_trading_page(browser, page)

        snap = await read_snapshot(chosen)
        print(json.dumps(snap.__dict__, ensure_ascii=False, indent=2))

        news = await read_news_ticker(chosen)
        print(json.dumps(
            {
                "news_visible_text": news.visible_text,
                "news_items": list(news.items),
                "news_fingerprint": news.fingerprint,
            },
            ensure_ascii=False,
            indent=2,
        ))

        # --- Dump order form HTML so we can write precise selectors ---
        print("\n=== ORDER FORM DIAGNOSIS ===")
        from .page import _best_root
        root = await _best_root(chosen)

        # Print all visible inputs
        print("\n-- Visible inputs on page --")
        try:
            inputs = root.locator("input:visible")
            n = await inputs.count()
            print(f"Found {n} visible inputs:")
            for i in range(n):
                inp = inputs.nth(i)
                try:
                    itype  = await inp.get_attribute("type") or "text"
                    iname  = await inp.get_attribute("name") or ""
                    iph    = await inp.get_attribute("placeholder") or ""
                    iid    = await inp.get_attribute("id") or ""
                    ival   = await inp.input_value()
                    print(f"  [{i}] type={itype!r} name={iname!r} id={iid!r} placeholder={iph!r} value={ival!r}")
                except Exception as e:
                    print(f"  [{i}] <error: {e}>")
        except Exception as e:
            print(f"  <error listing inputs: {e}>")

        # Print all visible selects
        print("\n-- Visible selects on page --")
        try:
            selects = root.locator("select:visible")
            n = await selects.count()
            print(f"Found {n} visible selects:")
            for i in range(n):
                sel = selects.nth(i)
                try:
                    sname = await sel.get_attribute("name") or ""
                    sid   = await sel.get_attribute("id") or ""
                    # get option texts
                    opts = await sel.locator("option").all_inner_texts()
                    print(f"  [{i}] name={sname!r} id={sid!r} options={opts}")
                except Exception as e:
                    print(f"  [{i}] <error: {e}>")
        except Exception as e:
            print(f"  <error listing selects: {e}>")

        # Dump inner HTML of the "Passer un ordre" section
        print("\n-- HTML of order entry section --")
        try:
            for selector in ("section, div, form, article", "div, section", "*"):
                candidate = root.locator(selector).filter(has_text="Passer un ordre").first
                if await candidate.count():
                    html = await candidate.inner_html()
                    # Truncate if very long
                    if len(html) > 4000:
                        html = html[:4000] + "\n... [truncated]"
                    print(html)
                    break
        except Exception as e:
            print(f"<error: {e}>")

        print("\n=== END FORM DIAGNOSIS ===\n")

        # Save form diagnosis to file too
        diag_path = out_dir / "form_diagnosis.txt"
        print(f"(Re-run and redirect output to see full diagnosis, or check {out_dir})")

        if not cfg.use_existing_chrome:
            print(f"Saved screenshots under: {out_dir}")
            print("Keeping the window open for 20s so you can see it...")
            await chosen.wait_for_timeout(20_000)
            await context.close()
            await browser.close()
        else:
            print(f"Saved screenshots under: {out_dir}")


if __name__ == "__main__":
    asyncio.run(main())

