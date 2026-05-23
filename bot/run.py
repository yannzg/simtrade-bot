from __future__ import annotations

import asyncio
import json
import random
from dataclasses import replace as _dc_replace
from pathlib import Path
from time import monotonic

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from .config import BotConfig, apply_scenario_overlay, load_config
from .gcp_env import ensure_env_loaded
from .news_strategy import decide_from_news_batch_with_source
from .run_log import RunLogger, make_run_log_path, news_source_from_reason
from .page import (
    ensure_on_trading_page,
    get_trading_url,
    is_trading_url,
    pick_best_trading_page,
    place_order,
    read_news_ticker,
    read_snapshot,
    wait_for_trading_ready,
)
from .intro_parse import parse_min_shares_target
from .session import (
    apply_min_shares_guard,
    apply_rel_perf_guard,
    load_sim_brief,
    relative_performance_eur,
    resolve_rel_perf_grading_target,
)
from .strategy import decide


async def _connect_browser(cfg: BotConfig) -> tuple[Playwright, Browser, BrowserContext, Page]:
    pw = await async_playwright().start()
    if cfg.use_existing_chrome:
        browser = await pw.chromium.connect_over_cdp(cfg.cdp_url)
        context = browser.contexts[0] if browser.contexts else await browser.new_context()
        page = context.pages[0] if context.pages else await context.new_page()
        return pw, browser, context, page
    browser = await pw.chromium.launch(headless=cfg.headless, slow_mo=cfg.slow_mo_ms)
    context = await browser.new_context()
    page = await context.new_page()
    return pw, browser, context, page


async def main() -> None:
    ensure_env_loaded()
    cfg_path = Path("config.json")
    if not cfg_path.exists():
        raise SystemExit("Missing config.json. Copy config.example.json -> config.json and edit it.")
    cfg = load_config(cfg_path)

    pw, browser, context, page = await _connect_browser(cfg)

    # Track weighted-average entry price of the current position
    entry_price: float | None = None
    last_pos: int | None = None
    last_protective_sig: tuple | None = None
    # Baseline ("no orders") state for relative performance
    baseline_cash: float | None = None
    baseline_pos: int | None = None
    target_pos: int | None = None
    # Cooldown: suppress technical buys for 45s after a news-driven sell
    last_news_sell_t: float = 0.0
    NEWS_SELL_COOLDOWN_S: float = 45.0
    # Rolling price history accumulated across polls (index 0 = oldest, -1 = newest)
    price_history: list[float] = []
    run_logger = RunLogger(None)
    run_summary: dict[str, object] = {
        "orders_placed": 0,
        "news_headlines": 0,
        "last_rel_perf_eur": None,
        "peak_rel_perf_eur": None,
        "min_rel_perf_eur": None,
        "stop_reason": "exit",
    }

    try:
        # Auto-accept blocking JS dialogs (alerts/confirm) that can appear on order submission.
        def _wire_dialogs(p: Page) -> None:
            try:
                async def _safe_accept(d):
                    try:
                        await d.accept()
                    except Exception:
                        # Dialog can disappear before accept() runs; ignore.
                        pass

                p.on("dialog", lambda d: asyncio.create_task(_safe_accept(d)))
            except Exception:
                pass

        for ctx in browser.contexts:
            for p in ctx.pages:
                _wire_dialogs(p)
            try:
                ctx.on("page", lambda p: _wire_dialogs(p))
            except Exception:
                pass

        if cfg.use_existing_chrome:
            page = await pick_best_trading_page(browser, page)
        else:
            await page.goto(cfg.url, wait_until="domcontentloaded")
            await page.wait_for_timeout(600)

        # Optional: presentation → Lancer la simulation → Trading (default: manual launch).
        if cfg.auto_start_simulation:
            from .nav import start_simulation_from_presentation

            await start_simulation_from_presentation(page)
        # Ensure we land on the trading page, not the analysis page.
        # News rules override technical below; rel_perf guards apply after merge.
        await ensure_on_trading_page(page)
        locked_trading_url = await get_trading_url(page)
        if locked_trading_url:
            print(f"[run] Locked trading URL: {locked_trading_url}")

        # Wait for sim timeline before intro tab / heavy scraping (avoids freezing Chrome).
        await wait_for_trading_ready(
            page,
            timeout_s=cfg.sim_ready_wait_s,
            poll_ms=1000,
        )

        if cfg.startup_form_diag:
            from .page import _best_root

            _root = await _best_root(page)
            form_info = await _root.evaluate("""() => {
                return Array.from(document.querySelectorAll('form')).map(f => ({
                    action: f.action,
                    fields: Array.from(f.elements).map(e => ({
                        tag: e.tagName, name: e.name, type: e.type, value: e.value
                    }))
                }));
            }""")
            for form in form_info:
                for field in form.get("fields", []):
                    if (field.get("type") or "").lower() == "password":
                        field["value"] = "***"
            print(f"[form-diag] forms={json.dumps(form_info, ensure_ascii=False)}")

        sim_brief = await load_sim_brief(
            browser, page, read_intro=cfg.read_intro_at_start
        )
        cfg = apply_scenario_overlay(cfg, sim_brief.code_scenario)
        run_logger = RunLogger(
            make_run_log_path(sim_brief.id_simulation)
            if cfg.run_log_enabled
            else None
        )
        run_summary["id_simulation"] = sim_brief.id_simulation
        run_summary["code_scenario"] = sim_brief.code_scenario
        run_summary["dry_run"] = cfg.dry_run
        run_logger.event(
            "session",
            id_simulation=sim_brief.id_simulation,
            code_scenario=sim_brief.code_scenario,
            title=sim_brief.title,
            dry_run=cfg.dry_run,
        )

        rel_min, rel_max, rel_soft_cap, rel_target_source = resolve_rel_perf_grading_target(
            sim_brief, cfg
        )
        if cfg.read_intro_at_start and sim_brief.expected_rel_max_eur is None:
            print(
                json.dumps(
                    {
                        "warning": "intro_notation_missing",
                        "message": (
                            "Could not read Notation rel-perf range from intro; "
                            f"using fallback {rel_soft_cap:.0f} € ({rel_target_source}). "
                            "Set expected_rel_max_eur in config/scenarios/{code}.json for this sim."
                        ),
                        "code_scenario": sim_brief.code_scenario,
                        "intro_source": sim_brief.intro_source,
                    },
                    ensure_ascii=False,
                )
            )
        print(
            json.dumps(
                {
                    "session": {
                        "code_scenario": sim_brief.code_scenario,
                        "id_simulation": sim_brief.id_simulation,
                        "intro_source": sim_brief.intro_source,
                        "intro_url": sim_brief.intro_url,
                        "title": sim_brief.title,
                        "objective": sim_brief.objective_line,
                        "intro_hints": (
                            sim_brief.intro_hints.to_log_dict()
                            if sim_brief.intro_hints
                            else None
                        ),
                        "grading": {
                            "notation_rel_range_eur": [rel_min, rel_max],
                            "notation_rel_target_eur": rel_max,
                            "rel_target_source": rel_target_source,
                            "rel_perf_soft_cap_eur": rel_soft_cap,
                        },
                        "do_nothing_baseline": (
                            "first snapshot cash+shares (varies per simulation; set on first poll)"
                        ),
                        "goal": (
                            f"maximize rel perf vs do-nothing baseline; "
                            f"aim ~{rel_max:.0f} € for this scenario ({rel_target_source})"
                            if rel_max is not None
                            else "maximize relative performance vs do-nothing baseline"
                        ),
                    }
                },
                ensure_ascii=False,
            )
        )

        min_shares_target: int | None = None
        if sim_brief.intro_hints and sim_brief.intro_hints.min_shares_target:
            min_shares_target = sim_brief.intro_hints.min_shares_target
            target_pos = min_shares_target
            print(
                json.dumps(
                    {"min_shares_target": min_shares_target, "target_pos": target_pos},
                    ensure_ascii=False,
                )
            )

        last_action_t = monotonic()
        consecutive_empty = 0
        signal_streak = 0   # consecutive polls where signal exceeded threshold
        last_signal_side = ""
        seen_news: set[str] = set()
        last_news_fp = ""
        traded_news: set[str] = set()
        pending_trade_news_line: str | None = None
        buy_max_price = cfg.buy_max_price
        sell_min_price = cfg.sell_min_price
        price_bounds_set = False
        while True:
            # IMPORTANT: Don't keep re-picking tabs every loop; it can switch to
            # a non-trading page and we lose the order form. Stay on the current page.
            try:
                cur_url = page.url or ""
            except Exception:
                cur_url = ""
            if "statutSimulation=FN" in cur_url or "simulations_analyse.php" in cur_url:
                print("[run] Simulation finished (analysis page) — stopping bot.")
                run_summary["stop_reason"] = "analysis_page"
                break

            snap = await read_snapshot(page)
            print(f"[snap] price={snap.last_price} cash={snap.cash_eur} pos={snap.titles_qty} prices={len(snap.recent_prices)} bid={snap.best_bid} ask={snap.best_ask}")

            # Scale technical price guards once (BDF ~120€; config may still say 11/8).
            if (
                not price_bounds_set
                and cfg.auto_price_bounds
                and snap.last_price
                and snap.last_price > 20
            ):
                buy_max_price = snap.last_price * 2.0
                sell_min_price = snap.last_price * 0.3
                price_bounds_set = True
                print(
                    json.dumps(
                        {
                            "auto_price_bounds": True,
                            "buy_max_price": buy_max_price,
                            "sell_min_price": sell_min_price,
                        },
                        ensure_ascii=False,
                    )
                )

            # News ticker: poll every loop; accumulate new headlines across the ~5 min run.
            fresh_news_lines: list[str] = []
            try:
                news = await read_news_ticker(page)
                if news.fingerprint != last_news_fp:
                    last_news_fp = news.fingerprint
                    candidates = list(news.items)
                    if not candidates and news.visible_text:
                        candidates = [news.visible_text]
                    for line in candidates:
                        if line not in seen_news:
                            seen_news.add(line)
                            fresh_news_lines.append(line)
                            ms = parse_min_shares_target(line)
                            if ms is not None and (min_shares_target is None or ms > min_shares_target):
                                min_shares_target = ms
                                target_pos = ms
                                print(
                                    json.dumps(
                                        {"min_shares_target": ms, "from": "news"},
                                        ensure_ascii=False,
                                    )
                                )
                            print(
                                json.dumps(
                                    {
                                        "news_new": line,
                                        "news_count": len(seen_news),
                                        "news_all": sorted(seen_news),
                                    },
                                    ensure_ascii=False,
                                )
                            )
                            run_logger.event("news_new", headline=line)
                            run_summary["news_headlines"] = len(seen_news)
            except Exception as e:
                print(json.dumps({"news_error": str(e)}, ensure_ascii=False))

            if fresh_news_lines and any(
                "fin de la simulation" in ln.lower()
                or "fermeture du marché" in ln.lower()
                or "fermeture du marche" in ln.lower()
                for ln in fresh_news_lines
            ):
                print("[run] Simulation ended (market close headline) — stopping bot.")
                run_summary["stop_reason"] = "market_close"
                break

            # If key fields are missing we're probably on the wrong page — navigate back
            if snap.cash_eur is None and snap.titles_qty is None and not snap.recent_prices:
                consecutive_empty += 1
                try:
                    print(f"[run] empty snap #{consecutive_empty} — current URL: {page.url}")
                    body_snip = (await page.locator("body").inner_text(timeout=800))[:300].replace("\n", " ")
                    print(f"[run] page text preview: {body_snip!r}")
                except Exception:
                    pass
                if consecutive_empty >= 3:
                    if "statutSimulation=FN" in page.url or "simulations_analyse.php" in page.url:
                        print("[run] Simulation finished (analysis page) — stopping bot.")
                        run_summary["stop_reason"] = "analysis_page"
                        break
                    if is_trading_url(page.url):
                        if consecutive_empty == 3:
                            print(
                                "[run] Trading URL OK but no market data yet — "
                                "not reloading (that freezes the sim). "
                                "Start timeline in Chrome or wait for prices."
                            )
                        if cfg.reload_on_empty_snap and consecutive_empty >= 15:
                            print("[run] Still empty after long wait — one reload attempt")
                            if locked_trading_url:
                                try:
                                    await page.goto(
                                        locked_trading_url, wait_until="domcontentloaded"
                                    )
                                    await page.wait_for_timeout(2000)
                                except Exception:
                                    pass
                            consecutive_empty = 0
                    else:
                        print("[run] Not on Trading URL — navigating back")
                        if locked_trading_url:
                            try:
                                await page.goto(
                                    locked_trading_url, wait_until="domcontentloaded"
                                )
                                await page.wait_for_timeout(1200)
                            except Exception:
                                pass
                        await ensure_on_trading_page(page)
                        if cfg.use_existing_chrome:
                            try:
                                page = await pick_best_trading_page(browser, page)
                            except Exception:
                                pass
                        consecutive_empty = 0
                await page.wait_for_timeout(cfg.poll_interval_ms)
                continue
            consecutive_empty = 0

            # Accumulate a rolling price buffer (up to 300 polls ≈ 90 s at 300 ms)
            # so decide() sees 90 seconds of context instead of the 3-second page window.
            if snap.last_price:
                price_history.append(float(snap.last_price))
                if len(price_history) > 300:
                    price_history = price_history[-300:]

            # Establish baseline on first valid snapshot
            if (
                baseline_cash is None
                and snap.cash_eur is not None
                and snap.titles_qty is not None
                and (snap.last_price or (snap.recent_prices[0] if snap.recent_prices else None))
            ):
                baseline_cash = float(snap.cash_eur)
                baseline_pos = int(snap.titles_qty)
                if min_shares_target is not None:
                    target_pos = min_shares_target
                elif cfg.target_position_qty is None:
                    target_pos = baseline_pos
                else:
                    target_pos = int(cfg.target_position_qty)
                # Initialize entry_price for the pre-existing position so sell_floor = starting price.
                # Without this, entry_price stays None → sell_floor = sell_min_price (~45€),
                # allowing the bot to sell initial shares far below their acquisition cost.
                if snap.titles_qty and snap.titles_qty > 0 and snap.last_price:
                    entry_price = float(snap.last_price)
                    last_pos = int(snap.titles_qty)
                print(
                    json.dumps(
                        {
                            "do_nothing_baseline": {
                                "cash_eur": baseline_cash,
                                "shares": baseline_pos,
                            },
                            "target_pos": target_pos,
                            "position_band_qty": cfg.position_band_qty,
                            "entry_price_init": entry_price,
                            "notation_rel_target_eur": rel_max,
                        },
                        ensure_ascii=False,
                    )
                )

            # Log relative performance (portfolio value vs do-nothing)
            try:
                px = snap.last_price or (snap.recent_prices[0] if snap.recent_prices else None)
                if (
                    px is not None
                    and snap.cash_eur is not None
                    and snap.titles_qty is not None
                    and baseline_cash is not None
                    and baseline_pos is not None
                ):
                    actual_val = float(snap.cash_eur) + int(snap.titles_qty) * float(px)
                    base_val = float(baseline_cash) + int(baseline_pos) * float(px)
                    rel = actual_val - base_val
                    rel_r = round(rel, 2)
                    print(json.dumps({"rel_perf_eur": rel_r, "px": px}, ensure_ascii=False))
                    run_logger.event(
                        "snap",
                        rel_perf_eur=rel_r,
                        px=px,
                        cash=snap.cash_eur,
                        pos=snap.titles_qty,
                    )
                    run_summary["last_rel_perf_eur"] = rel_r
                    peak = run_summary.get("peak_rel_perf_eur")
                    trough = run_summary.get("min_rel_perf_eur")
                    run_summary["peak_rel_perf_eur"] = rel_r if peak is None else max(float(peak), rel_r)
                    run_summary["min_rel_perf_eur"] = rel_r if trough is None else min(float(trough), rel_r)
                    if (
                        cfg.rel_perf_stop_bot_eur is not None
                        and rel <= cfg.rel_perf_stop_bot_eur
                    ):
                        print(
                            json.dumps(
                                {
                                    "stop_bot": True,
                                    "rel_perf_eur": round(rel, 2),
                                    "floor": cfg.rel_perf_stop_bot_eur,
                                },
                                ensure_ascii=False,
                            )
                        )
                        run_logger.event("stop_bot", rel_perf_eur=round(rel, 2))
                        run_summary["stop_reason"] = "rel_perf_floor"
                        break
            except Exception:
                pass

            # Update cost-basis tracking whenever position size changes
            if snap.titles_qty is not None:
                current_pos = snap.titles_qty
                if last_pos is not None and snap.last_price:
                    if current_pos > last_pos:
                        bought = current_pos - last_pos
                        if entry_price is None or last_pos == 0:
                            entry_price = snap.last_price
                        else:
                            entry_price = (
                                entry_price * last_pos + snap.last_price * bought
                            ) / current_pos
                    elif current_pos == 0:
                        entry_price = None
                last_pos = current_pos

            # Place/update protective orders (stop-loss + optional take-profit)
            # We keep this separate from the alpha logic so risk control is always active.
            try:
                pos_now = snap.titles_qty or 0
                if (
                    cfg.protective_orders_enabled
                    and pos_now > 0
                    and entry_price is not None
                    and entry_price > 0
                ):
                    stop_type = (cfg.stop_order_type or "ASD").upper()
                    stop_type = stop_type if stop_type in ("ASD", "APD") else "ASD"
                    stop_trigger = float(entry_price) * (1.0 - float(cfg.stop_loss_pct))
                    stop_limit = None
                    if stop_type == "APD":
                        off = max(0.0, float(cfg.stop_limit_offset_pct))
                        stop_limit = stop_trigger * (1.0 - off)

                    tp_limit = None
                    if cfg.take_profit_order_enabled:
                        tp_limit = float(entry_price) * (1.0 + float(cfg.take_profit_pct))

                    # Signature prevents re-submitting identical orders every loop.
                    sig = (
                        int(pos_now),
                        round(float(entry_price), 4),
                        stop_type,
                        round(stop_trigger, 4),
                        round(stop_limit, 4) if stop_limit is not None else None,
                        round(tp_limit, 4) if tp_limit is not None else None,
                    )
                    if sig != last_protective_sig:
                        # Stop order covers the full position. Do not also submit a
                        # full-position take-profit unless SimTrade exposes OCO/cancel
                        # semantics; two independent sells can over-cover the position.
                        await place_order(
                            page,
                            side="sell",
                            qty=int(pos_now),
                            order_type=stop_type,
                            trigger_price=stop_trigger,
                            limit_price=stop_limit,
                            dry_run=cfg.dry_run,
                        )
                        if tp_limit is not None:
                            print(
                                json.dumps(
                                    {
                                        "protective_take_profit_skipped": True,
                                        "reason": "stop order already covers full position",
                                        "limit": tp_limit,
                                    },
                                    ensure_ascii=False,
                                )
                            )
                        last_protective_sig = sig
                elif (snap.titles_qty or 0) == 0:
                    last_protective_sig = None
            except Exception as e:
                print(json.dumps({"protective_error": str(e)}, ensure_ascii=False))

            # Give decide() the full 90-second rolling history instead of the 3-second page window.
            # recent_prices[0] = most recent, so reverse the history buffer before passing.
            snap_for_decide = (
                _dc_replace(snap, recent_prices=list(reversed(price_history)))
                if len(price_history) >= cfg.min_prices
                else snap
            )

            tech_d = decide(
                snap_for_decide,
                fast_ema_alpha=cfg.fast_ema_alpha,
                slow_ema_alpha=cfg.slow_ema_alpha,
                momentum_threshold=cfg.momentum_threshold,
                spread_threshold=cfg.spread_threshold,
                allowed_order_types=cfg.allowed_order_types,
                target_position_qty=target_pos,
                position_band_qty=cfg.position_band_qty,
                max_order_qty=cfg.max_order_qty,
                max_position_qty=cfg.max_position_qty,
                min_cash_reserve_eur=cfg.min_cash_reserve_eur,
                stop_loss_pct=cfg.stop_loss_pct,
                min_prices=cfg.min_prices,
                take_profit_pct=cfg.take_profit_pct,
                entry_price=entry_price,
                buy_max_price=buy_max_price,
                sell_min_price=sell_min_price,
                sell_trail_pct=cfg.sell_trail_pct,
                buy_recovery_pct=cfg.buy_recovery_pct,
            )
            run_logger.event(
                "decide",
                source="technical",
                side=tech_d.side,
                qty=tech_d.qty,
                reason=tech_d.reason,
            )
            d = tech_d
            pending_trade_news_line = None

            rel_eur: float | None = None
            try:
                px = snap.last_price or (snap.recent_prices[0] if snap.recent_prices else None)
                if (
                    px is not None
                    and snap.cash_eur is not None
                    and snap.titles_qty is not None
                    and baseline_cash is not None
                    and baseline_pos is not None
                ):
                    rel_eur = relative_performance_eur(
                        float(snap.cash_eur),
                        int(snap.titles_qty),
                        float(px),
                        float(baseline_cash),
                        int(baseline_pos),
                    )
            except Exception:
                pass

            # Priority: news rules / LLM override technical (range/EMA) on fresh headlines.
            persist_needed = cfg.signal_persistence
            if cfg.news_trading_enabled and fresh_news_lines:
                actionable = [ln for ln in fresh_news_lines if ln not in traded_news]
                if actionable:
                    # Apply position-band cap to news orders too (was using raw max_position_qty,
                    # ignoring target_pos + band, which let news buy 1200 shares when band = 600).
                    effective_news_max_pos = cfg.max_position_qty
                    if target_pos is not None:
                        effective_news_max_pos = min(cfg.max_position_qty, target_pos + cfg.position_band_qty)
                    news_qty_cap = cfg.news_max_order_qty or min(cfg.max_order_qty, 400)
                    nd, news_source_line = await decide_from_news_batch_with_source(
                        actionable,
                        snap,
                        max_order_qty=news_qty_cap,
                        max_position_qty=effective_news_max_pos,
                        min_cash_reserve_eur=cfg.min_cash_reserve_eur,
                        sim_context=sim_brief.llm_context_block(),
                        code_scenario=sim_brief.code_scenario,
                        intro_hints=sim_brief.intro_hints,
                        rel_perf_eur=rel_eur,
                        news_rules_enabled=cfg.news_rules_enabled,
                        llm_fallback_enabled=cfg.llm_fallback_enabled,
                        llm_min_confidence=cfg.llm_min_confidence,
                        gcp_project_id=cfg.gcp_project_id,
                        gcp_region=cfg.gcp_region,
                        gcp_credentials_path=cfg.gcp_credentials_path,
                        model=cfg.llm_news_model,
                        llm_timeout_s=cfg.llm_news_timeout_s,
                    )
                    run_logger.event(
                        "news_decision",
                        headlines=actionable,
                        side=nd.side,
                        qty=nd.qty,
                        reason=nd.reason,
                        source=news_source_from_reason(nd.reason),
                    )
                    if nd.side in ("buy", "sell") and nd.qty > 0:
                        d = nd
                        pending_trade_news_line = news_source_line
                        persist_needed = cfg.news_signal_persistence
                        signal_streak = persist_needed
                        last_signal_side = d.side

            d = apply_min_shares_guard(
                d,
                position_qty=snap.titles_qty,
                min_shares_target=min_shares_target,
            )

            if cfg.rel_perf_focus:
                guarded = apply_rel_perf_guard(
                    d,
                    rel_perf_eur=rel_eur,
                    soft_cap_eur=rel_soft_cap,
                    floor_eur=cfg.rel_perf_floor_eur,
                )
                if guarded.side != d.side or guarded.reason != d.reason:
                    run_logger.event(
                        "rel_perf_guard",
                        before_side=d.side,
                        before_qty=d.qty,
                        after_side=guarded.side,
                        after_qty=guarded.qty,
                        rel_perf_eur=rel_eur,
                        reason=guarded.reason,
                    )
                d = guarded

            print(f"[decide] {d.side} qty={d.qty} reason={d.reason}")

            # Signal persistence for technical signals (news sets streak above).
            if d.side in ("buy", "sell") and not d.reason.startswith("news:"):
                if d.side == last_signal_side:
                    signal_streak += 1
                else:
                    signal_streak = 1
                    last_signal_side = d.side
            elif d.side not in ("buy", "sell"):
                signal_streak = 0
                last_signal_side = ""

            now = monotonic()
            # Suppress technical buys for NEWS_SELL_COOLDOWN_S after a news-driven sell.
            # Without this, the bot can sell on bad news then immediately buy back as
            # the market reprices — paying the full spike spread on the rebuy.
            in_news_sell_cooldown = (
                d.side == "buy"
                and not d.reason.startswith("news")
                and (now - last_news_sell_t) < NEWS_SELL_COOLDOWN_S
            )
            if in_news_sell_cooldown:
                print(
                    f"[skip] news-sell cooldown: {now - last_news_sell_t:.0f}s / "
                    f"{NEWS_SELL_COOLDOWN_S:.0f}s remaining"
                )
            should_act = (
                d.side in ("buy", "sell")
                and d.qty > 0
                and signal_streak >= persist_needed
                and (now - last_action_t) >= cfg.min_trade_interval_s
                and not in_news_sell_cooldown
            )
            if d.side in ("buy", "sell") and d.qty > 0 and not should_act and not in_news_sell_cooldown:
                print(
                    f"[skip] side={d.side} streak={signal_streak}/{persist_needed} "
                    f"interval={now - last_action_t:.1f}s/{cfg.min_trade_interval_s}s"
                )
            if (
                should_act
                and d.side == "buy"
                and baseline_pos is not None
                and snap.titles_qty is not None
                and int(snap.titles_qty) - int(baseline_pos) >= cfg.max_shares_above_baseline
            ):
                skip_reason = (
                    f"already +{int(snap.titles_qty) - int(baseline_pos)} shares vs baseline "
                    f"(cap {cfg.max_shares_above_baseline})"
                )
                print(
                    json.dumps(
                        {"skip_buy": True, "reason": skip_reason},
                        ensure_ascii=False,
                    )
                )
                run_logger.event("skip_buy", reason=skip_reason, rel_perf_eur=rel_eur)
                should_act = False

            if should_act:
                run_logger.event(
                    "order_intent",
                    side=d.side,
                    qty=d.qty,
                    reason=d.reason,
                    rel_perf_eur=rel_eur,
                )

            if should_act:
                if cfg.pre_order_delay_ms > 0:
                    await page.wait_for_timeout(cfg.pre_order_delay_ms)
                print(
                    json.dumps(
                        {
                            "side": d.side,
                            "qty": d.qty,
                            "type": d.order_type,
                            "limit": d.limit_price,
                            "reason": d.reason,
                            "dry_run": cfg.dry_run,
                            "last_price": snap.last_price,
                            "entry_price": entry_price,
                            "gain": snap.gain_eur,
                            "cash": snap.cash_eur,
                            "pos": snap.titles_qty,
                            "best_bid": snap.best_bid,
                            "best_ask": snap.best_ask,
                        },
                        ensure_ascii=False,
                    )
                )
                try:
                    ok = await place_order(
                        page,
                        side=d.side,
                        qty=d.qty,
                        order_type=d.order_type,
                        trigger_price=d.trigger_price,
                        limit_price=d.limit_price,
                        dry_run=cfg.dry_run,
                        verify=cfg.order_verify_enabled and not cfg.dry_run,
                    )
                except Exception as exc:
                    print(json.dumps({"order_error": str(exc)}, ensure_ascii=False))
                else:
                    if ok:
                        run_logger.event("order_placed", side=d.side, qty=d.qty, reason=d.reason)
                        run_summary["orders_placed"] = int(run_summary["orders_placed"]) + 1
                        if "news(" in d.reason or d.reason.startswith("news"):
                            if pending_trade_news_line:
                                traded_news.add(pending_trade_news_line)
                            if d.side == "sell":
                                last_news_sell_t = monotonic()
                    else:
                        print(json.dumps({"order_failed": True, "reason": d.reason}, ensure_ascii=False))
                last_action_t = monotonic()

            # Jittered poll interval: ±30% of base so timing is never perfectly regular
            jitter = random.uniform(0.7, 1.3)
            await page.wait_for_timeout(int(cfg.poll_interval_ms * jitter))
    finally:
        run_logger.event("run_summary", **run_summary)
        if not cfg.use_existing_chrome:
            await context.close()
            await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())
