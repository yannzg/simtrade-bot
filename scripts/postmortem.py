#!/usr/bin/env python3
"""Print a human-readable post-simulation report from artifacts/run-*.jsonl."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow `python scripts/postmortem.py` without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.run_log import news_source_from_reason  # noqa: E402

_SPARK = "▁▂▃▄▅▆▇█"


def _load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rows.append(json.loads(line))
    return rows


def _fmt_ts(ts: str) -> str:
    if not ts:
        return "?"
    return ts.replace("T", " ").replace("+00:00", "Z")[:19]


def _sparkline(values: list[float], width: int = 48) -> str:
    if not values:
        return "(no data)"
    if len(values) == 1:
        return _SPARK[0]
    step = max(1, len(values) // width)
    sampled = values[::step][:width]
    lo, hi = min(sampled), max(sampled)
    if hi == lo:
        return _SPARK[-1] * len(sampled)
    out = []
    for v in sampled:
        idx = int((v - lo) / (hi - lo) * (len(_SPARK) - 1))
        out.append(_SPARK[idx])
    return "".join(out)


def _section(title: str) -> None:
    print()
    print(title)
    print("-" * len(title))


def _print_session(rows: list[dict]) -> None:
    session = next((r for r in rows if r.get("kind") == "session"), None)
    summary = next((r for r in reversed(rows) if r.get("kind") == "run_summary"), None)
    _section("Session")
    if session:
        print(
            f"  id={session.get('id_simulation')}  scenario={session.get('code_scenario')}  "
            f"dry_run={session.get('dry_run')}"
        )
        if session.get("title"):
            print(f"  title: {session['title']}")
    else:
        print("  (no session event)")
    if summary:
        print(
            f"  stop: {summary.get('stop_reason')}  orders: {summary.get('orders_placed')}  "
            f"news: {summary.get('news_headlines')}"
        )
        last = summary.get("last_rel_perf_eur")
        peak = summary.get("peak_rel_perf_eur")
        trough = summary.get("min_rel_perf_eur")
        if last is not None:
            print(
                f"  rel_perf €: last={last}  peak={peak}  min={trough}"
            )


def _print_news_timeline(rows: list[dict]) -> None:
    _section("News timeline")
    news = [r for r in rows if r.get("kind") == "news_new"]
    if not news:
        print("  (none)")
        return
    for r in news:
        print(f"  {_fmt_ts(r.get('ts', ''))}  {r.get('headline', '')}")


def _print_news_decisions(rows: list[dict]) -> None:
    _section("News decisions (rule vs LLM)")
    decisions = [r for r in rows if r.get("kind") == "news_decision"]
    if not decisions:
        print("  (none)")
        return
    counts: dict[str, int] = {}
    for r in decisions:
        src = r.get("source") or news_source_from_reason(str(r.get("reason", "")))
        counts[src] = counts.get(src, 0) + 1
        headlines = r.get("headlines") or []
        head = headlines[0] if headlines else "?"
        print(
            f"  {_fmt_ts(r.get('ts', ''))}  [{src}]  {r.get('side')} x{r.get('qty')}  "
            f"{head[:72]}"
        )
        reason = str(r.get("reason", ""))
        if reason:
            print(f"           {reason[:100]}")
    print(f"  totals: {', '.join(f'{k}={v}' for k, v in sorted(counts.items()))}")


def _print_orders(rows: list[dict]) -> None:
    _section("Orders")
    intents = [r for r in rows if r.get("kind") == "order_intent"]
    placed = [r for r in rows if r.get("kind") == "order_placed"]
    if not intents and not placed:
        print("  (none)")
        return
    if intents:
        print("  intents:")
        for r in intents:
            print(
                f"    {_fmt_ts(r.get('ts', ''))}  {r.get('side')} x{r.get('qty')}  "
                f"rel={r.get('rel_perf_eur')}  {str(r.get('reason', ''))[:80]}"
            )
    if placed:
        print("  placed:")
        for r in placed:
            print(
                f"    {_fmt_ts(r.get('ts', ''))}  {r.get('side')} x{r.get('qty')}  "
                f"{str(r.get('reason', ''))[:80]}"
            )


def _print_guards(rows: list[dict]) -> None:
    guards = [r for r in rows if r.get("kind") == "rel_perf_guard"]
    skips = [r for r in rows if r.get("kind") == "skip_buy"]
    if not guards and not skips:
        return
    _section("Guards / skips")
    for r in guards:
        print(
            f"  {_fmt_ts(r.get('ts', ''))}  rel_perf_guard  "
            f"{r.get('before_side')}→{r.get('after_side')}  rel={r.get('rel_perf_eur')}  "
            f"{r.get('reason', '')[:72]}"
        )
    for r in skips:
        print(f"  {_fmt_ts(r.get('ts', ''))}  skip_buy  {r.get('reason', '')[:72]}")


def _print_rel_perf_curve(rows: list[dict]) -> None:
    _section("Relative performance")
    snaps = [r for r in rows if r.get("kind") == "snap"]
    vals = [float(r["rel_perf_eur"]) for r in snaps if r.get("rel_perf_eur") is not None]
    if not vals:
        print("  (no snap events)")
        return
    print(f"  samples: {len(vals)}  min={min(vals):.2f}€  max={max(vals):.2f}€  last={vals[-1]:.2f}€")
    print(f"  {_sparkline(vals)}")
    # Show a few anchor points (start, ~25%, ~50%, ~75%, end)
    anchors = []
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        idx = min(len(vals) - 1, int(frac * (len(vals) - 1)))
        ts = snaps[idx].get("ts", "")
        anchors.append(f"{_fmt_ts(ts)}={vals[idx]:.0f}€")
    print(f"  anchors: {' → '.join(anchors)}")


def report(path: Path) -> None:
    if not path.is_file():
        raise SystemExit(f"File not found: {path}")
    rows = _load_rows(path)
    if not rows:
        raise SystemExit(f"Empty log: {path}")
    print(f"Postmortem: {path}  ({len(rows)} events)")
    _print_session(rows)
    _print_news_timeline(rows)
    _print_news_decisions(rows)
    _print_orders(rows)
    _print_guards(rows)
    _print_rel_perf_curve(rows)
    stop = next((r for r in reversed(rows) if r.get("kind") == "stop_bot"), None)
    if stop:
        print()
        print(f"Stopped early: rel_perf={stop.get('rel_perf_eur')}€")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path, help="Path to artifacts/run-{id}.jsonl")
    args = parser.parse_args()
    report(args.jsonl)


if __name__ == "__main__":
    main()
