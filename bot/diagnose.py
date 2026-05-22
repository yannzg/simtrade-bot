from __future__ import annotations

import asyncio
import json
from pathlib import Path
from time import time

from playwright.async_api import BrowserContext, Page, async_playwright

from .config import load_config
from .page import (
    _best_root,
    diagnose_order_form,
    pick_best_trading_page,
    read_news_ticker,
    read_snapshot,
)


def _mark(ok: bool) -> str:
    return "OK" if ok else "FAIL"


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


def _build_checklist(
    *,
    cdp_ok: bool,
    trading_ok: bool,
    snap: dict,
    news: dict,
    form: dict,
) -> list[tuple[str, bool, str]]:
    rows: list[tuple[str, bool, str]] = [
        ("cdp_connected", cdp_ok, "Chrome remote debugging on cdp_url"),
        ("trading_page", trading_ok, "Passer un ordre / Cash disponible visible"),
        ("snapshot.last_price", snap.get("last_price") is not None, "Dernier cours"),
        ("snapshot.cash_eur", snap.get("cash_eur") is not None, "Cash disponible"),
        ("snapshot.titles_qty", snap.get("titles_qty") is not None, "Titres disponibles"),
        ("snapshot.best_bid", snap.get("best_bid") is not None, "Carnet — best bid"),
        ("snapshot.best_ask", snap.get("best_ask") is not None, "Carnet — best ask"),
        (
            "snapshot.recent_prices",
            bool(snap.get("recent_prices")),
            "Dernières transactions (≥1 price)",
        ),
        (
            "news.ticker",
            bool(news.get("visible_text") or news.get("items")),
            "#ticker01 / bandeau defilant",
        ),
        ("form.type_ordre", bool(form.get("type_ordre_found")), "[name=type_ordre]"),
        ("form.type_mar", bool(form.get("type_ordre_has_mar")), "Option (MAR)"),
        ("form.type_lim", bool(form.get("type_ordre_has_lim")), "Option (LIM)"),
        ("form.type_ml", bool(form.get("type_ordre_has_ml")), "Option (ML)"),
        ("form.qte_ordre", bool(form.get("qte_ordre_found")), "[name=qte_ordre]"),
        ("form.montant_ordre", bool(form.get("montant_ordre_found")), "Limit price field"),
        ("form.submit_buy", bool(form.get("submit_buy")), "input[value=Acheter]"),
        ("form.submit_sell", bool(form.get("submit_sell")), "input[value=Vendre]"),
    ]
    return rows


async def main() -> None:
    cfg_path = Path("config.json")
    if not cfg_path.exists():
        raise SystemExit("Missing config.json. Copy config.example.json -> config.json and edit it.")
    cfg = load_config(cfg_path)

    cdp_ok = True
    async with async_playwright() as pw:
        if cfg.use_existing_chrome:
            try:
                browser = await pw.chromium.connect_over_cdp(cfg.cdp_url)
            except Exception as e:
                cdp_ok = False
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

        trading_ok = await _page_has_trading_text(chosen)
        try:
            print(f"[chosen] url={chosen.url!r}")
        except Exception:
            pass

        snap = await read_snapshot(chosen)
        print(json.dumps(snap.__dict__, ensure_ascii=False, indent=2))

        news = await read_news_ticker(chosen)
        news_payload = {
            "news_visible_text": news.visible_text,
            "news_items": list(news.items),
            "news_fingerprint": news.fingerprint,
        }
        print(json.dumps(news_payload, ensure_ascii=False, indent=2))

        root = await _best_root(chosen)
        form = await diagnose_order_form(root)

        print("\n=== ORDER FORM DIAGNOSIS ===")
        print(json.dumps(form, ensure_ascii=False, indent=2))

        print("\n-- Visible inputs on page --")
        try:
            inputs = root.locator("input:visible")
            n = await inputs.count()
            print(f"Found {n} visible inputs:")
            for i in range(min(n, 25)):
                inp = inputs.nth(i)
                try:
                    itype = await inp.get_attribute("type") or "text"
                    iname = await inp.get_attribute("name") or ""
                    iid = await inp.get_attribute("id") or ""
                    ival = await inp.input_value()
                    print(f"  [{i}] type={itype!r} name={iname!r} id={iid!r} value={ival!r}")
                except Exception as e:
                    print(f"  [{i}] <error: {e}>")
        except Exception as e:
            print(f"  <error listing inputs: {e}>")

        print("\n-- Visible selects on page --")
        try:
            selects = root.locator("select:visible")
            n = await selects.count()
            print(f"Found {n} visible selects:")
            for i in range(n):
                sel = selects.nth(i)
                try:
                    sname = await sel.get_attribute("name") or ""
                    sid = await sel.get_attribute("id") or ""
                    opts = await sel.locator("option").all_inner_texts()
                    print(f"  [{i}] name={sname!r} id={sid!r} options={opts}")
                except Exception as e:
                    print(f"  [{i}] <error: {e}>")
        except Exception as e:
            print(f"  <error listing selects: {e}>")

        checklist = _build_checklist(
            cdp_ok=cdp_ok,
            trading_ok=trading_ok,
            snap=snap.__dict__,
            news=news_payload,
            form=form,
        )
        print("\n=== DIAGNOSE CHECKLIST ===")
        n_fail = 0
        for key, ok, hint in checklist:
            print(f"[{_mark(ok)}] {key}  — {hint}")
            if not ok:
                n_fail += 1
        print(f"\nSummary: {len(checklist) - n_fail}/{len(checklist)} passed")
        if n_fail:
            print("Fix FAIL items before setting dry_run: false.")

        checklist_path = out_dir / "checklist.json"
        checklist_path.write_text(
            json.dumps(
                {
                    "summary": {"passed": len(checklist) - n_fail, "total": len(checklist)},
                    "items": [
                        {"key": k, "ok": ok, "hint": h} for k, ok, h in checklist
                    ],
                    "snapshot": snap.__dict__,
                    "news": news_payload,
                    "form": form,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        print("\n=== END FORM DIAGNOSIS ===\n")
        print(f"Saved screenshots + {checklist_path}")

        if not cfg.use_existing_chrome:
            print("Keeping the window open for 20s so you can see it...")
            await chosen.wait_for_timeout(20_000)
            await context.close()
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
