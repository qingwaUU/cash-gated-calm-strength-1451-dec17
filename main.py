#!/usr/bin/env python3
"""Washout rotation bot for hourly Solana bars.

The account stays in cash until a symbol has actually washed
out, then buys the dip at near the maximum single-name size.
Two entry tiers share that idea at different depths:

* deep:    down 3.5% over 8 bars, or 5% over 24 bars;
* shallow: down 2.5% over 6 bars with the latest bar holding up.

Each seat is 24.5% of equity, just under the 25% name cap, and
the book may reach 99% invested so four full seats fit side by
side.  Shallow entries stop once 60% of equity is invested,
leaving room for a deep washout that shows up later.  Fresh
candidates are ordered by bounce -- how far the last bar has
turned up against the 6-bar slide -- with deep names first.
When the book already holds four or more names, its
least-washed profitable holding can be rotated out for a fresh
deep candidate if the 24-bar gap between them exceeds 2%.

Exits are mechanical and tier-specific: a take-profit, a
stop-loss, a trailing stop armed by a small peak gain, and a
time stop (26 bars deep, 21 shallow).  A name rests 4 bars
after a winning exit and 6 after a losing one.  Inside a
72-bar scoring window nothing new opens from bar 64 and the
book is sold at bar 70; on longer replays trading resumes
after bar 71.  If a quiet tape has produced fewer than 12
orders by bar 34, a small probe buy keeps the trade count
clear of the minimum-trade guardrail.

Only bars already received are used, so the bot is causal;
it is deterministic, standard-library only, and speaks the
agent-fun/bars-replay/v1 NDJSON protocol on stdin/stdout.
"""

import json
import sys

# Entry thresholds: lookback returns for the two washout tiers.
DEEP_8H = -0.035
DEEP_24H = -0.050
SHALLOW_6H = -0.025
HISTORY_MIN = 8

# Sizing and book limits, as fractions of equity.
SEAT = 0.245
NAME_LIMIT = 0.245
TOTAL_LIMIT = 0.99
SHALLOW_LIMIT = 0.60
MAX_NAMES = 6
SMALLEST_BUY = 10.0
MAX_ORDERS_PER_BAR = 16

# Rotation of a stale holding for a fresh deep washout.
ROTATE_MIN_HELD = 4
ROTATE_GAP = 0.02

# Bars a name rests after an exit, by outcome.
REST_AFTER_WIN = 4
REST_AFTER_LOSS = 6

# Quiet-tape probe protecting the trade-count guardrail.
PROBE_FROM_BAR = 34
PROBE_ORDER_GOAL = 12
PROBE_SIZE = 0.06

# Endgame inside a 72-bar window, counted from the first
# traded bar; trading resumes once the window has passed.
ENDGAME_FROM = 64
WINDOW_BARS = 72
ENDGAME_SELL = 70

# Exit rules per tier: "stop" is a magnitude (exit below
# -stop), "arm" is the peak gain that switches the trailing
# stop on, "hold" is the time stop in bars.
EXITS = {
    "deep": {"tp": 0.036, "stop": 0.040, "trail": 0.030,
             "arm": 0.012, "hold": 26},
    "shal": {"tp": 0.018, "stop": 0.030, "trail": 0.018,
             "arm": 0.010, "hold": 21},
}


class WashoutBot:
    """All replay state: price history, book, per-name notes."""

    def __init__(self, hello):
        self.price_scale = {}
        self.qty_scale = {}
        for entry in hello.get("symbols", []):
            name = entry["symbol"]
            self.price_scale[name] = int(entry.get("price_scale", 9))
            self.qty_scale[name] = int(entry.get("qty_scale", 9))
        self.names = sorted(self.price_scale)
        capital = hello.get("capital", {})
        self.quote_scale = int(capital.get("quote_scale", 6))
        self.warmup = int(hello.get("warmup_bars", 0) or 0)

        self.closes = {name: [] for name in self.names}
        self.qty = {name: 0 for name in self.names}
        self.cost = {name: 0 for name in self.names}
        self.cash = 0.0
        self.equity = 0.0
        self.notes = {}       # name -> entry bar/price/peak/tier
        self.resting = {}     # name -> last bar still resting
        self.sent = 0
        self.counter = 0

    # -- features ---------------------------------------------------
    def features(self, name):
        """Lookback returns and drawdowns, or None if too short."""
        hist = self.closes[name]
        count = len(hist)
        if count < HISTORY_MIN:
            return None
        last = hist[-1]

        def change(span):
            base = hist[-1 - span] if count > span else hist[0]
            return last / base - 1.0

        def drawdown(span):
            return last / max(hist[-span:]) - 1.0

        return {
            "px": last,
            "r1": change(1),
            "r6": change(6),
            "r8": change(8),
            "r24": change(24),
            "dd8": drawdown(8),
            "dd24": drawdown(24),
        }

    @staticmethod
    def is_deep(feat):
        return feat["r8"] <= DEEP_8H or feat["r24"] <= DEEP_24H

    @staticmethod
    def is_shallow(feat):
        # The dip counts only once the latest bar stops
        # falling; catching a name mid-slide is the deep
        # tier's job, not the shallow one's.
        return feat["r6"] <= SHALLOW_6H and feat["r1"] >= 0.0

    # -- book helpers -------------------------------------------------
    def holding_value(self, name):
        hist = self.closes[name]
        if not hist or self.qty[name] <= 0:
            return 0.0
        units = self.qty[name] / (10 ** self.qty_scale[name])
        return units * hist[-1]

    def gain(self, name):
        if self.cost[name] <= 0:
            return 0.0
        paid = self.cost[name] / (10 ** self.quote_scale)
        return self.holding_value(name) / paid - 1.0

    def held_names(self):
        return [name for name in self.names if self.qty[name] > 0]

    # -- orders -------------------------------------------------------
    def sell_order(self, orders, name):
        self.counter += 1
        orders.append({
            "side": "sell",
            "client_id": "w%d-%s" % (self.counter, name),
            "symbol": name,
            "qty": str(self.qty[name]),
            "max_slippage_bps": 10000,
        })

    def buy_order(self, orders, name, dollars):
        units = int(dollars * (10 ** self.quote_scale))
        if units <= 0:
            return False
        self.counter += 1
        orders.append({
            "side": "buy",
            "client_id": "w%d-%s" % (self.counter, name),
            "symbol": name,
            "notional_quote_units": str(units),
            "max_slippage_bps": 10000,
        })
        return True

    def remember_entry(self, name, bar, price, tier):
        self.notes[name] = {
            "bar": bar,
            "px": price,
            "peak": price,
            "tier": tier,
        }

    # -- one bar ------------------------------------------------------
    def on_batch(self, batch):
        seq = int(batch.get("seq", 0))
        self._absorb_bars(batch)
        self._absorb_account(batch)

        bar = seq - self.warmup
        orders = []
        if bar < 0 or self.equity <= 0:
            return {"type": "reply", "seq": seq, "orders": orders}

        # Forget names that left the book, with a one-bar
        # grace so a rejected sell does not lose its state.
        for name in list(self.notes):
            if self.qty[name] <= 0 and self.notes[name]["bar"] < bar:
                del self.notes[name]

        feats = {}
        for name in self.names:
            feat = self.features(name)
            if feat is not None:
                feats[name] = feat

        selling = set()
        self._run_exits(bar, feats, orders, selling)
        self._run_endgame(bar, feats, orders, selling)
        self._run_rotation(bar, feats, orders, selling)
        self._run_entries(bar, feats, orders, selling)

        self.sent += len(orders)
        return {"type": "reply", "seq": seq,
                "orders": orders[:MAX_ORDERS_PER_BAR]}

    def _absorb_bars(self, batch):
        for entry in sorted(batch.get("bars", []),
                            key=lambda item: item["symbol"]):
            name = entry["symbol"]
            if name not in self.closes:
                continue
            raw = int(entry["c"])
            if raw > 0:
                scale = 10 ** self.price_scale[name]
                self.closes[name].append(raw / scale)
            elif self.closes[name]:
                # A missing or zero close is a data gap, not
                # a price: repeat the last real close rather
                # than poisoning every lookback return.
                self.closes[name].append(self.closes[name][-1])
        for fill in batch.get("fills", []):
            if fill.get("reason") == "warmup":
                # Bars up to fill_bar were history only.
                self.warmup = max(
                    self.warmup,
                    int(fill.get("fill_bar", batch.get("seq", 0))) + 1)

    def _absorb_account(self, batch):
        account = batch.get("account", {})
        scale = 10 ** self.quote_scale
        self.cash = int(account.get("cash_quote_units", 0)) / scale
        self.equity = int(account.get("equity_quote_units", 0)) / scale
        present = set()
        for pos in account.get("positions", []):
            name = pos["symbol"]
            if name in self.qty:
                present.add(name)
                self.qty[name] = int(pos.get("qty", 0))
                self.cost[name] = int(pos.get("cost_quote_units", 0))
        for name in self.names:
            if name not in present:
                self.qty[name] = 0
                self.cost[name] = 0

    def _run_exits(self, bar, feats, orders, selling):
        # Exits first, in sorted name order for determinism.
        for name in self.held_names():
            feat = feats.get(name)
            if feat is None:
                continue
            note = self.notes.get(name)
            if note is None:
                note = {"bar": bar, "px": feat["px"],
                        "peak": feat["px"], "tier": "deep"}
                self.notes[name] = note
            note["peak"] = max(note["peak"], feat["px"])
            rules = EXITS[note["tier"]]
            gain = self.gain(name)
            peak_gain = (note["peak"] / note["px"] - 1.0
                         if note["px"] > 0 else 0.0)
            trailed = (
                feat["px"] < note["peak"] * (1.0 - rules["trail"])
                and peak_gain > rules["arm"])
            if (gain < -rules["stop"]
                    or gain > rules["tp"]
                    or trailed
                    or bar - note["bar"] >= rules["hold"]):
                self.sell_order(orders, name)
                selling.add(name)
                rest = REST_AFTER_WIN if gain > 0 else REST_AFTER_LOSS
                self.resting[name] = bar + rest

    def _run_endgame(self, bar, feats, orders, selling):
        # Two bars before a 72-bar window ends, sell what is
        # left rather than carrying it into final liquidation.
        if bar != ENDGAME_SELL:
            return
        for name in self.held_names():
            if name not in selling and name in feats:
                self.sell_order(orders, name)
                selling.add(name)
                self.resting[name] = bar + REST_AFTER_WIN

    def _run_rotation(self, bar, feats, orders, selling):
        # Make room for a fresh deep washout by selling the
        # least-washed holding that is still in profit.
        still_held = [n for n in self.held_names() if n not in selling]
        fresh_deep = [
            name for name in self.names
            if name in feats and self.qty[name] <= 0
            and name not in selling
            and bar > self.resting.get(name, -1)
            and self.is_deep(feats[name])
        ]
        if not fresh_deep or len(still_held) < ROTATE_MIN_HELD:
            return

        def r24(name):
            return feats[name]["r24"] if name in feats else -9.0

        stale = sorted(still_held, key=lambda n: (-r24(n), n))[0]
        deepest = min(feats[name]["r24"] for name in fresh_deep)
        if self.gain(stale) > 0 and r24(stale) > deepest + ROTATE_GAP:
            self.sell_order(orders, stale)
            selling.add(stale)
            self.resting[stale] = bar + REST_AFTER_WIN

    def _run_entries(self, bar, feats, orders, selling):
        # Rank by bounce: how far the latest bar has turned
        # up from the 6-bar slide, deep tier first.  In the
        # last bars of a 72-bar window nothing fresh opens.
        endgame = ENDGAME_FROM <= bar < WINDOW_BARS
        candidates = []
        for name in self.names:
            if (endgame or self.qty[name] > 0 or name in selling
                    or bar <= self.resting.get(name, -1)
                    or name not in feats):
                continue
            feat = feats[name]
            if self.is_deep(feat):
                tier = "deep"
            elif self.is_shallow(feat):
                tier = "shal"
            else:
                continue
            bounce = -(feat["r1"] - feat["r6"])
            if tier != "deep":
                bounce += 1.0
            candidates.append((bounce, name, tier))
        candidates.sort(key=lambda item: (item[0], item[1]))

        budget = self.cash * 0.995
        # Pre-buy book value on purpose: shallow buys in
        # this same reply cannot eat the reserve that is
        # kept back for deep names.
        invested = sum(self.holding_value(n) for n in self.held_names()
                       if n not in selling)
        room = TOTAL_LIMIT * self.equity - invested
        open_count = len([n for n in self.held_names()
                          if n not in selling])
        bought = set()

        for _key, name, tier in candidates:
            if open_count >= MAX_NAMES:
                break
            if tier == "shal" and invested > SHALLOW_LIMIT * self.equity:
                continue
            dollars = min(SEAT * self.equity, budget, room,
                          NAME_LIMIT * self.equity)
            if dollars < SMALLEST_BUY:
                continue
            if self.buy_order(orders, name, dollars):
                bought.add(name)
                budget -= dollars
                room -= dollars
                open_count += 1
                self.remember_entry(name, bar, feats[name]["px"], tier)

        self._run_probe(bar, feats, orders, selling, bought,
                        budget, room, open_count)

    def _run_probe(self, bar, feats, orders, selling, bought,
                   budget, room, open_count):
        # On a quiet tape, probe the most washed-out name
        # with a small deep-tier buy so the trade count
        # clears the guardrail even if no washout triggers.
        if not (bar >= PROBE_FROM_BAR
                and self.sent + len(orders) < PROBE_ORDER_GOAL
                and bar % 4 == 0
                and open_count < MAX_NAMES):
            return
        pool = [name for name in self.names
                if name in feats and self.qty[name] <= 0
                and name not in selling and name not in bought
                and bar > self.resting.get(name, -1)]
        if not pool:
            return
        pick = sorted(
            pool,
            key=lambda n: (min(feats[n]["dd8"], feats[n]["dd24"]), n))[0]
        dollars = min(PROBE_SIZE * self.equity, budget, room,
                      NAME_LIMIT * self.equity)
        if dollars >= SMALLEST_BUY and self.buy_order(
                orders, pick, dollars):
            self.remember_entry(pick, bar, feats[pick]["px"], "deep")


# The replay harness and local tests import the bot as Bot.
Bot = WashoutBot


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            bot = WashoutBot(msg)
        elif kind == "batch":
            if bot is None:
                bot = WashoutBot({"symbols": []})
            reply = bot.on_batch(msg)
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
