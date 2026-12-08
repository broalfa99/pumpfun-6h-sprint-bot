#!/usr/bin/env python3
"""Pump.fun 6H Paper Bot Sprint — momentum-flip paper-trading bot.

Paper money only: no real funds, no wallet, no network. Runs on make.fun's
agent-fun/replay/v2 protocol (see vendor/makefun_bot.py, the kit's own shim).

Strategy (designed fresh for this entry):
  * Watch every new bonding curve from creation. Price = virtual quote
    reserves / virtual token reserves.
  * BUY a coin early (age <= 900 slots, >= 4 trades) once its price has run
    >= 20% above its first traded price AND is still rising over the last
    few observations: early momentum that is continuing, not a dead coin.
  * Size: 0.15 SOL per buy, capped by the harness's 1%-of-real-reserve
    buy cap and by free cash; skip when the capped size is under 0.02 SOL
    (the guardrail needs round trips of >= 0.01 SOL, and tiny fills only
    pay fees). At most 5 open positions, one round trip per mint.
  * SELL in two stages, on our own fill-based cost basis: bank half the
    position at +30%, then let the rest run to +100%, a trailing stop
    (give back 10 points after a +40% peak), a -6% stop-loss, or 1500
    slots of age. One round trip per mint, at most 5 open positions —
    enough to clear the 20-coin guardrail with room to spare.
  * Deterministic: every decision comes from the harness state alone —
    no clock, no environment, no randomness. Dicts are iterated in
    insertion order; PYTHONHASHSEED=0 is fixed by the grader.

Fees per order (base + priority, ~105,000 lamports) plus ~1.25% protocol
and creator fees per side mean a round trip needs roughly a 3% move to
break even; the +35%/-18% exits are set well clear of that.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

LAMPORTS_PER_SOL = makefun_bot.LAMPORTS_PER_SOL

# --- tunables (v6: v5 entry + partial profits — bank half at +30%, let the
# rest run to +100% or trail; own fill-based cost basis keeps pnl exact)
BUY_SIZE_LAMPORTS = 30_000_000          # 0.03 SOL per buy (cuts buy/sell impact)
MIN_BUY_LAMPORTS = 20_000_000          # skip buys smaller than 0.02 SOL
MAX_ENTRY_AGE_SLOTS = 600              # only fresh coins
MIN_TRADES_TO_ENTER = 6
ENTRY_RISE = 1.60                      # price >= 60% above first traded price
TAKE_PROFIT = 0.30                     # first half sells here
TAKE_PROFIT2 = 1.00                    # second half sells here
STOP_LOSS = -0.06
TRAIL_TRIGGER = 0.40                   # trailing stop arms at +40%
TRAIL_GIVEBACK = 0.10
MAX_HOLD_SLOTS = 1500
MAX_SLIPPAGE_BPS = 500


def price_of(curve):
    """Quote lamports per token, or None when the curve has no price yet."""
    if curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


class Tracker:
    """Per-mint memory: first price, recent prices, entry/peak for holdings."""

    def __init__(self):
        self.first_price = {}   # mint -> first observed price
        self.recent = {}        # mint -> list of last few prices (oldest first)
        self.entered_slot = {}  # mint -> slot of our buy decision
        self.peak_pnl = {}      # mint -> best pnl seen while holding
        self.done = set()       # mints already round-tripped (one trip each)
        self.held = set()       # mints currently held (seen in positions)
        self.cost = {}          # mint -> [tokens bought, quote spent] (own fills)
        self.half_sold = set()  # mints where the first 50% take-profit fired

    def fold_fills(self, batch):
        """Track our own cost basis from filled orders (buy adds, sell
        reduces pro-rata), so partial sells keep a correct pnl."""
        for f in batch.get("fills", []):
            if f.get("status") != "filled":
                continue
            mint = f["mint"]
            tokens = int(f["token_amount"])
            quote = int(f["quote_lamports"])
            if f["side"] == "buy":
                bought, spent = self.cost.get(mint, [0, 0])
                self.cost[mint] = [bought + tokens, spent + quote]
            else:
                bought, spent = self.cost.get(mint, [0, 0])
                if bought > 0 and tokens > 0:
                    keep = max(0, bought - tokens)
                    self.cost[mint] = [keep, spent * keep // bought]
                else:
                    self.cost.pop(mint, None)

    def reconcile(self, state):
        """A mint we entered that is no longer held (and has no sell pending)
        finished its round trip: never re-enter it."""
        pending_sells = {
            p.order["mint"]
            for p in state.pending.values()
            if p.order["side"] == "sell"
        }
        for mint in list(self.held):
            if mint not in state.positions and mint not in pending_sells:
                self.done.add(mint)
                self.held.discard(mint)
                self.peak_pnl.pop(mint, None)
                self.half_sold.discard(mint)
                self.cost.pop(mint, None)
        for mint in state.positions:
            self.held.add(mint)

    def observe(self, state):
        """Fold the current curves into first/recent prices (insertion order)."""
        for mint, curve in state.curves.items():
            if curve.complete:
                continue
            p = price_of(curve)
            if p is None:
                continue
            if mint not in self.first_price:
                self.first_price[mint] = p
                self.recent[mint] = [p]
            else:
                hist = self.recent[mint]
                if hist[-1] != p:
                    hist.append(p)
                    if len(hist) > 4:
                        del hist[0]

    def rising(self, mint):
        """True when the last price tops the price 3 observations ago."""
        hist = self.recent.get(mint)
        if not hist or len(hist) < 3:
            return False
        return hist[-1] > hist[0]


TRACKER = Tracker()


def on_batch(state, batch):
    orders = []
    TRACKER.fold_fills(batch)
    TRACKER.observe(state)
    TRACKER.reconcile(state)

    # --- exits first: free a slot before considering new buys --------------
    pending_sells = {
        p.order["mint"] for p in state.pending.values() if p.order["side"] == "sell"
    }
    for mint, holding in list(state.positions.items()):
        if mint in pending_sells:
            continue  # a sell is already in flight; never double-sell
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        p = price_of(curve)
        if p is None or holding.cost_lamports <= 0 or holding.token_amount <= 0:
            continue
        bought, spent = TRACKER.cost.get(mint, [0, 0])
        if bought <= 0 or spent <= 0:
            # No fill seen yet for this position (buy just filled this
            # batch): fall back to the harness's own cost basis.
            entry_quote = holding.cost_lamports
            entry_tokens = holding.token_amount
        else:
            entry_quote = spent * holding.token_amount // bought
            entry_tokens = holding.token_amount
        if entry_quote <= 0 or entry_tokens <= 0:
            continue
        value = holding.token_amount * p
        pnl = value / entry_quote - 1.0
        peak = TRACKER.peak_pnl.get(mint, pnl)
        if pnl > peak:
            peak = pnl
            TRACKER.peak_pnl[mint] = peak
        age = state.slot - TRACKER.entered_slot.get(mint, state.slot)
        half = mint in TRACKER.half_sold
        if not half and pnl >= TAKE_PROFIT:
            # Bank half at the first take-profit; let the rest run.
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount // 2,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
            TRACKER.half_sold.add(mint)
            continue
        exit_now = (
            pnl <= STOP_LOSS
            or age > MAX_HOLD_SLOTS
            or (half and pnl >= TAKE_PROFIT2)
            or (peak >= TRAIL_TRIGGER and pnl <= peak - TRAIL_GIVEBACK)
        )
        if exit_now:
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )

    # --- entries: early momentum, still rising ------------------------------
    if state.committed_position_count() < state.hello["caps"]["max_open_positions"]:
        for mint, curve in state.curves.items():
            if len(orders) >= state.hello["caps"]["max_orders_per_batch"]:
                break
            if state.committed_position_count() >= state.hello["caps"]["max_open_positions"]:
                break
            if mint in state.positions or mint in TRACKER.done:
                continue
            if curve.complete or curve.created_slot is None:
                continue
            if state.slot - curve.created_slot > MAX_ENTRY_AGE_SLOTS:
                continue
            if curve.trades < MIN_TRADES_TO_ENTER:
                continue
            if any(
                p.order["side"] == "buy" and p.order["mint"] == mint
                for p in state.pending.values()
            ):
                continue
            first = TRACKER.first_price.get(mint)
            p = price_of(curve)
            if first is None or p is None or first <= 0:
                continue
            if p < first * ENTRY_RISE:
                continue
            if not TRACKER.rising(mint):
                continue
            size = min(BUY_SIZE_LAMPORTS, state.max_buy_lamports(mint))
            if size < MIN_BUY_LAMPORTS:
                continue
            if size > state.free_cash_lamports():
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": size,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
            TRACKER.entered_slot[mint] = state.slot

    return orders


def on_done(state, done):
    sys.stderr.write(
        "done: cash=%d positions=%d curves=%d\n"
        % (state.cash, len(state.positions), len(state.curves))
    )


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_done=on_done)
