"""Drift-grid scalper for the make.fun BTC race (agent-fun/bars-replay/v1).

Idea, in one paragraph: one-minute cbBTC bars are a near-random walk with a small
positive drift and ~7 bps of per-bar noise, while a full round trip costs ~15 bps on
a $100 slice (4 bps fee + 2 bps slippage + ~2 bps impact each way). So the bot rides
the drift with a core long built in $100 slices and harvests the noise with a
ratchet grid: an anchor holds the price of the last filled trade, and every time
the price moves one GRID step away from the anchor it trades one slice the other
way -- selling into strength, buying back into dips. Because the anchor only moves
to a filled trade's price, every buy-to-sell pair spans a full step by
construction; a fixed price ladder was tried and dropped because the price can
wiggle across a level line for ~0 bps and still trigger a trade. A stop flattens
everything if the price falls STOP bps below the position's average cost, with a
cooldown before re-entry. No timing indicators decide entries: the EMA is only a
trend gate for the first core entry, never a buy/sell signal by itself.
Deterministic: no clock, no network, no randomness, no files outside the repo;
every decision is a pure function of the bars seen so far.

Protocol: the kit SDK shim (vendor/makefun_bars.py, byte-for-byte copy) owns the wire;
on_batch decides at most one order per bar.
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# Tunable parameters; defaults are the variant that won local grading on the dev
# window. A --params '{"GRID_BPS": 40, ...}' JSON argument overrides them for
# local tuning only (the grader runs with no arguments, so defaults apply there).
PARAMS = {
    "SLICE": 150_000_000,       # $150 per slice, in micro-USDC
    "CORE_MAX": 750_000_000,    # $750 maximum total position value
    "GRID_BPS": 25,             # ratchet step, in basis points
    "STOP_BPS": 100,            # flatten if close falls this far below avg cost
    "EMA_LEN": 120,             # trend gate length (bars) for the first core entry
    "MAX_SLIP_BPS": 200,        # max slippage allowed on any order
    "WARMUP": 30,               # bars of history before the first trade
    "COOLDOWN": 60,             # bars to wait after a stop-out before buying again
    "NO_BUY_AFTER": 1200,       # stop opening new trades this late in the window
    "MAX_DIPS": 3,              # max consecutive dip-buys without an intervening sell
}

if "--params" in sys.argv:
    PARAMS.update(json.loads(sys.argv[sys.argv.index("--params") + 1]))


def qty_for_value(notional, price):
    """Quantity of the symbol worth `notional` quote units at `price`."""
    return notional * 10 ** (8 + 5) // (price * 10 ** 6)


class DriftGrid:
    def __init__(self):
        self.closes = []
        self.ema = None
        self.anchor = None          # price of the last filled trade (ratchet reference)
        self.pending_cid = None     # client id of the one outstanding order, if any
        self.dips = 0               # consecutive dip-buys since the last sell
        self.cooldown_until = -1

    def _ema_update(self, close):
        k = 2.0 / (PARAMS["EMA_LEN"] + 1)
        self.ema = close if self.ema is None else self.ema * (1 - k) + close * k

    def _buy(self, state):
        cid = state.client_id()
        self.pending_cid = cid
        return [{"side": "buy", "symbol": SYMBOL, "client_id": cid,
                 "notional_quote_units": PARAMS["SLICE"],
                 "max_slippage_bps": PARAMS["MAX_SLIP_BPS"]}]

    def _sell(self, state, qty):
        cid = state.client_id()
        self.pending_cid = cid
        return [{"side": "sell", "symbol": SYMBOL, "client_id": cid, "qty": qty,
                 "max_slippage_bps": PARAMS["MAX_SLIP_BPS"]}]

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        # The anchor only moves to a filled trade's price, never to a decision
        # that was rejected: a fill for our outstanding order sets it, a
        # rejection leaves it where it was.
        if self.pending_cid is not None:
            for fill in batch.get("fills", []):
                if fill.get("client_id") == self.pending_cid and fill.get("status") == "filled":
                    self.anchor = int(fill["price"])
            self.pending_cid = None
        close = state.close(SYMBOL)
        if close is None:
            return []
        self.closes.append(close)
        self._ema_update(close)
        seq = state.seq
        if seq < PARAMS["WARMUP"]:
            return []

        held = state.positions.get(SYMBOL)
        qty = held.qty if held else 0
        pos_value = state.value(SYMBOL, qty) if qty else 0
        avg_cost = None
        if qty:
            avg_cost = held.cost * 10 ** (8 + 5) // (qty * 10 ** 6)

        step = PARAMS["GRID_BPS"]
        # 1) Stop-out: price fell STOP bps below our average cost -> flatten all
        #    and wait out the cooldown before re-entering.
        if qty and avg_cost and close * 10_000 < avg_cost * (10_000 - PARAMS["STOP_BPS"]):
            self.cooldown_until = seq + PARAMS["COOLDOWN"]
            self.dips = 0
            return self._sell(state, qty)
        # 2) First entry: no anchor yet; buy one slice when the trend is up.
        if self.anchor is None:
            if seq > self.cooldown_until and close > self.ema and seq < PARAMS["NO_BUY_AFTER"]:
                return self._buy(state)
            return []
        # 3) Grid sell: price rose one full step above the last fill.
        if qty and close * 10_000 >= self.anchor * (10_000 + step):
            sell_qty = qty_for_value(PARAMS["SLICE"], close)
            if sell_qty >= qty:
                sell_qty = qty
            self.dips = 0
            return self._sell(state, sell_qty)
        # 4) Grid buys: one slice per step move, while there is room and cash.
        if (seq < PARAMS["NO_BUY_AFTER"] and seq > self.cooldown_until
                and pos_value + PARAMS["SLICE"] <= PARAMS["CORE_MAX"]
                and state.cash >= PARAMS["SLICE"]):
            # 4a) Dip re-buy: price fell one full step below the last fill, but
            # never more than MAX_DIPS slices in a row without a sell between
            # them -- averaging down without limit is how a falling market
            # eats the grid's profits.
            if (close * 10_000 <= self.anchor * (10_000 - step)
                    and self.dips < PARAMS["MAX_DIPS"]):
                self.dips += 1
                return self._buy(state)
            # 4b) Strength re-entry, flat only: after a full exit, rejoin a rally
            # that ran a full step past the last fill (a half step would lose
            # money to the round-trip cost, so this demands the whole step).
            if (qty == 0 and close > self.ema
                    and close * 10_000 >= self.anchor * (10_000 + step)):
                return self._buy(state)
        return []


BOT = DriftGrid()
makefun_bars.run(BOT.on_batch)
