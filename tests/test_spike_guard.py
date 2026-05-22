from __future__ import annotations

from bot.strategy import spike_guard_blocks_buy


def test_spike_guard_blocks_market_buy() -> None:
    assert spike_guard_blocks_buy(
        best_ask=10.5, last=10.0, order_type="MAR", limit_price=None
    )


def test_spike_guard_blocks_ml_buy() -> None:
    assert spike_guard_blocks_buy(
        best_ask=10.5, last=10.0, order_type="ML", limit_price=None
    )


def test_spike_guard_allows_lim_at_last() -> None:
    assert not spike_guard_blocks_buy(
        best_ask=10.5, last=10.0, order_type="LIM", limit_price=10.0
    )


def test_spike_guard_blocks_lim_at_ask() -> None:
    assert spike_guard_blocks_buy(
        best_ask=10.5, last=10.0, order_type="LIM", limit_price=10.5
    )


def test_spike_guard_inactive_when_ask_near_last() -> None:
    assert not spike_guard_blocks_buy(
        best_ask=10.1, last=10.0, order_type="MAR", limit_price=None
    )
