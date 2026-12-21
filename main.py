"""Hourly cross-asset paper-trading bot for the bars-replay/v1 hello/batch/orders protocol.

Idea, in one breath: every bar arrives in a batch, and most batches deserve no
orders at all.  Six bars apart the bot reviews the whole universe.  It scores
each symbol mostly on how far its close has sagged below its own slow average
(a washout worth renting), tempered by relative strength so the weakest
falling knife is not automatically the favourite, and by a volatility penalty
so a wild name must offer a deeper dip to earn the same slot.  Washouts get
bought; when market breadth is healthy the strongest trending names may fill
the remaining slots, which keeps the bot invested if the tape simply climbs.
Cash is the default in a weak tape, which is how it tries to stay ahead of
buy-and-hold when holding everything loses money.

Exits use hysteresis rather than a fresh ranking every hour: a position is
sold when it has recovered (close back over its fast average with momentum
no longer washed out), when its trend breaks badly, or when a hard loss /
take-profit band is hit between reviews.  Whole positions only, never small
trims, because each round trip pays fee, slippage and pool impact.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

REVIEW_EVERY = 8          # bars between portfolio reviews
MAX_SLOTS = 4             # most names held at once
SLOT_WEIGHT = 0.24        # target fraction of equity per name (cap is 0.25)
DIP_DEPTH = -0.015        # close vs slow average that counts as a washout
RSI_WASHOUT = 38.0        # ... or an RSI this low
STOP_LOSS = -0.06        # hard exit between reviews
TAKE_PROFIT = 0.07        # bank a fast win instead of round-tripping it
MAX_SLIPPAGE_BPS = 300    # generous bound; impact on these pools is far less
FINAL_START_MS = 1797984000000  # 2026-12-23T00:00:00Z, the 72-bar final window
FINAL_LAST_BUY_SEQ = 65   # in that window, stop opening near the flatten

closes = {}      # symbol -> list of float closes, oldest first
entry_seq = {}   # symbol -> seq at which the current position was decided
peak_value = {}  # symbol -> best mark value seen since entry (trailing guard)


def ema(values, span):
    """Exponential moving average of the tail of values, seeded at its head."""
    if not values:
        return 0.0
    alpha = 2.0 / (span + 1.0)
    acc = values[0]
    for value in values[1:]:
        acc = alpha * value + (1.0 - alpha) * acc
    return acc


def rsi(values, span=14):
    """Plain RSI over the last span moves; 50 while history is too short."""
    if len(values) < 3:
        return 50.0
    window = values[-(span + 1):]
    gains = 0.0
    losses = 0.0
    for prev, cur in zip(window, window[1:]):
        move = cur - prev
        if move > 0:
            gains += move
        else:
            losses -= move
    if losses == 0.0:
        return 100.0 if gains > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def pct_move(values, bars_back):
    """Fractional move over bars_back bars, or since the first bar if shorter."""
    if len(values) < 2:
        return 0.0
    anchor = values[max(0, len(values) - 1 - bars_back)]
    if anchor <= 0:
        return 0.0
    return values[-1] / anchor - 1.0


def hourly_vol(values, span=24):
    """Stdev of hourly log returns over the recent window."""
    window = values[-(span + 1):]
    if len(window) < 4:
        return 0.01
    rets = [math.log(b / a) for a, b in zip(window, window[1:]) if a > 0 and b > 0]
    if len(rets) < 3:
        return 0.01
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var)


def snapshot(symbol):
    """All the per-symbol readings one review needs, from closes alone."""
    values = closes[symbol]
    price = values[-1]
    fast = ema(values[-36:], 12)
    slow = ema(values[-72:], 24)
    return {
        "symbol": symbol,
        "price": price,
        "fast": fast,
        "slow": slow,
        "dip": price / slow - 1.0 if slow > 0 else 0.0,
        "above_fast": price > fast,
        "rsi": rsi(values),
        "mom6": pct_move(values, 6),
        "mom12": pct_move(values, 12),
        "mom24": pct_move(values, 24),
        "vol": hourly_vol(values),
    }


def dip_score(snap):
    """Rank washouts: depth first, then relative strength, minus wildness."""
    depth = -snap["dip"]
    washed = max(0.0, (42.0 - snap["rsi"]) / 100.0)
    strength = 0.35 * snap["mom24"] + 0.20 * snap["mom12"]
    wildness = 1.5 * max(0.0, snap["vol"] - 0.008)
    return 2.0 * depth + washed + strength - wildness


def trend_score(snap):
    """Rank climbers for healthy-breadth slots: steady, not vertical."""
    return snap["mom12"] + 0.5 * snap["mom24"] - 1.0 * max(0.0, snap["vol"] - 0.010)


def is_washout(snap):
    return snap["dip"] <= DIP_DEPTH or snap["rsi"] <= RSI_WASHOUT


def recovered(snap):
    """The dip has healed: back over the fast average, RSI out of the basement."""
    return snap["above_fast"] and snap["rsi"] >= 50.0 and snap["dip"] >= -0.008


def broken(snap):
    """Trend damage severe enough to stop renting the dip."""
    return snap["mom12"] <= -0.045 and snap["dip"] <= -0.03 and snap["mom6"] < 0


def sell_order(state, symbol):
    holding = state.positions.get(symbol)
    if holding is None or holding.qty <= 0:
        return None
    return {
        "side": "sell",
        "symbol": symbol,
        "qty": holding.qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def buy_order(state, symbol, budget):
    """Spend budget quote units on symbol, respecting cash and weight room."""
    room = state.weight_room(symbol)
    spend = min(budget, state.cash, room)
    # Keep a small cash buffer so fees never make the fill bounce.
    spend = int(spend * 0.995)
    if spend <= 0:
        return None
    return {
        "side": "buy",
        "symbol": symbol,
        "notional_quote_units": spend,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def guard_exits(state):
    """Between reviews, only the hard bands may force a sale."""
    orders = []
    for symbol, holding in list(state.positions.items()):
        value = state.value(symbol, holding.qty)
        if holding.cost <= 0 or value <= 0:
            continue
        pnl = value / holding.cost - 1.0
        peak_value[symbol] = max(peak_value.get(symbol, value), value)
        trailing = value / peak_value[symbol] - 1.0 if peak_value[symbol] > 0 else 0.0
        if pnl <= STOP_LOSS or pnl >= TAKE_PROFIT or (pnl > 0.03 and trailing <= -0.035):
            order = sell_order(state, symbol)
            if order is not None:
                orders.append(order)
                entry_seq.pop(symbol, None)
                peak_value.pop(symbol, None)
    return orders


def review(state, snaps):
    """One portfolio review: heal/break exits first, then fill empty slots."""
    orders = []
    held = set(state.positions)

    for symbol in sorted(held):
        snap = snaps.get(symbol)
        if snap is None:
            continue
        age = state.seq - entry_seq.get(symbol, state.seq)
        stale = age >= 24 and snap["mom12"] < 0 and not is_washout(snap)
        if recovered(snap) or broken(snap) or stale:
            order = sell_order(state, symbol)
            if order is not None:
                orders.append(order)
                held.discard(symbol)
                entry_seq.pop(symbol, None)
                peak_value.pop(symbol, None)

    first_close = state.hello.get("first_close_ms", 0)
    if first_close >= FINAL_START_MS and state.seq > FINAL_LAST_BUY_SEQ:
        return orders

    breadth = sum(1 for s in snaps.values() if s["above_fast"]) / max(1, len(snaps))
    washouts = sorted(
        (s for s in snaps.values() if is_washout(s) and s["symbol"] not in held),
        key=lambda s: -dip_score(s),
    )
    climbers = sorted(
        (s for s in snaps.values() if s["symbol"] not in held and s["mom12"] > 0),
        key=lambda s: -trend_score(s),
    )

    picks = [s["symbol"] for s in washouts]
    if breadth >= 0.45:
        # Healthy tape: let steady climbers use slots no washout wants.
        for snap in climbers:
            if snap["symbol"] not in picks:
                picks.append(snap["symbol"])
    elif not held and not picks and state.seq >= 11:
        # Nothing washed out and nothing held: probe the least-weak name so
        # the bot is never a pure spectator for the whole window.
        probe = sorted(snaps.values(), key=lambda s: -trend_score(s))
        if probe and probe[0]["mom12"] > -0.01:
            picks = [probe[0]["symbol"]]

    budget = int(state.equity * SLOT_WEIGHT)
    # Sell proceeds in this same reply do not fund buys, and several buys
    # share one cash pile: track what is actually left to spend.
    cash_left = state.cash
    for symbol in picks:
        if len(held) >= MAX_SLOTS:
            break
        order = buy_order(state, symbol, min(budget, cash_left))
        if order is not None:
            cash_left -= order["notional_quote_units"]
            orders.append(order)
            held.add(symbol)
            entry_seq[symbol] = state.seq
            peak_value.pop(symbol, None)
    return orders


def on_batch(state, batch):
    """Record this bar's closes, then decide orders for the next open."""
    for bar in batch.get("bars", []):
        symbol = bar["symbol"]
        info = state.symbols.get(symbol)
        if info is None:
            continue
        price = int(bar["c"]) / (10 ** info["price_scale"])
        if price > 0:
            closes.setdefault(symbol, []).append(price)

    if state.warming_up or state.seq < 5:
        return []
    if not closes:
        return []

    if state.seq % REVIEW_EVERY != REVIEW_EVERY - 1:
        return guard_exits(state)

    snaps = {symbol: snapshot(symbol) for symbol in closes if len(closes[symbol]) >= 4}
    if not snaps:
        return []
    orders = guard_exits(state)
    sold = {o["symbol"] for o in orders}
    # A name sold by the guard this bar is not re-bought in the same reply:
    # its proceeds cannot fund a buy until the next batch anyway.
    review_orders = review(state, snaps)
    orders.extend(o for o in review_orders if o["symbol"] not in sold)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
