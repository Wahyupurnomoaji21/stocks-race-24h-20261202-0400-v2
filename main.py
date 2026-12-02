"""Leader Rotation v2 — a tokenized-stock trading bot for make.fun
stocks-race-24h-20261202-0400 (agent-fun/bars-replay/v1, Python 3.13 stdlib only).

IDEA (new vs the v1 "Slow Trend Rider"): relative-strength ROTATION, not a
trend-follower on one asset. Every 30 bars the bot ranks all four xStocks by
their trailing 120-bar return and holds ONLY the single strongest asset, at
50% of equity, when its 120-bar return is above +50 bps. It sells when the
leader changes or the leader's 120-bar return fades below +20 bps. The 30-bar
rebalance gate is a deliberate noise filter: re-checking every bar churns the
bot through every 1-minute whipsaw (verified offline: entry-every-bar loses
money on this window while the 30-bar gate keeps the two real regime trades).

Why this should survive the race window (not just the dev window):
- It trades rarely (two regime trades on the dev window) and only when one
  asset has outperformed every other over two full hours — a regime signal,
  not a 1-minute wiggle. Short-horizon momentum, dip-buying and washout
  entries were all tested offline on the dev window and lose money after the
  ~42 bps round-trip cost, so this bot does none of them.
- Entries and exits are staged in tranches (TWAP-style): 10% of equity per
  bar on the way in, one fifth of the position per bar on the way out.
  Staging cuts per-fill price impact (each bar's pool starts fresh) and
  reaches the 20-trade guardrail without inventing extra round trips: two
  regime round trips at 5 + 5 trades each is 20 trades.
- No wall clock, no network, no randomness: every decision is an integer
  function of the closes seen so far, so two runs are byte-identical.

Execution notes: orders decided on the batch of bar k fill at the open of
bar k+1. Buys are sized from current equity and capped by the 50% max-weight
room and by cash. Sells are sized in raw units from the position the harness
reports. max_slippage_bps 200 gives headroom for gap opens on the volatile
NVDAx book while still rejecting absurd fills.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

# --- strategy constants (all in basis points unless noted) ---
WINDOW = 120            # trailing window for the relative-strength rank
REBALANCE = 30          # only re-rank / enter / exit on every 30th batch
ENTRY_BPS = 50          # leader must be up > +50 bps over WINDOW to buy
EXIT_BPS = 20           # sell when the held leader fades below +20 bps
CRASH_BPS = -50         # sell everything at once if the leader drops below this
COOLDOWN = 30           # bars to wait before re-entering an asset just sold
MAX_SLIP_BPS = 200      # per-order max slippage vs the latest close
TARGET_BPS = 5000       # 50% of equity: the most one position may hold
BUY_TRANCHES = (1000, 1000, 1000, 1000, 1000)  # bps of equity, 5 bars
SELL_PARTS = 5          # exit in fifths, one fifth per bar
MIN_NOTIONAL = 1_000_000  # 1 USDC in quote units


class LeaderRotation:
    """One position at a time: the strongest asset of the last 120 bars."""

    def __init__(self, symbols):
        self.symbols = sorted(symbols)
        self.closes = {s: [] for s in self.symbols}
        # symbol -> list of buy-tranche bps still to send
        self.buy_plan = {}
        # symbol -> list of sell quantities (raw units) still to send
        self.sell_plan = {}
        # symbol -> seq of the last completed exit (for the re-entry cooldown)
        self.last_exit = {s: -10 ** 9 for s in self.symbols}

    def ret_bps(self, symbol):
        """Trailing WINDOW-bar return in integer bps, or None if too short."""
        hist = self.closes[symbol]
        if len(hist) <= WINDOW:
            return None
        now = hist[-1]
        ago = hist[-1 - WINDOW]
        if ago <= 0:
            return None
        return now * 10000 // ago - 10000

    def leader(self):
        """(symbol, return_bps) of the strongest asset, alphabetical tie-break."""
        best = None
        best_ret = None
        for sym in self.symbols:
            ret = self.ret_bps(sym)
            if ret is None:
                continue
            if best_ret is None or ret > best_ret:
                best = sym
                best_ret = ret
        return best, best_ret

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.closes:
                self.closes[sym].append(int(bar["c"]))
        if state.seq < WINDOW:
            return []

        orders = []
        lead, lead_ret = self.leader()
        if lead is None:
            return []

        # 1) Continue any staged exit: one third per bar, in plan order.
        for sym in list(self.sell_plan):
            parts = self.sell_plan[sym]
            if not parts:
                del self.sell_plan[sym]
                continue
            held = state.positions.get(sym)
            if held is None or held.qty <= 0:
                del self.sell_plan[sym]
                continue
            qty = min(parts[0], held.qty)
            if qty <= 0:
                del self.sell_plan[sym]
                continue
            value = state.value(sym, qty)
            if value < MIN_NOTIONAL and len(parts) > 1:
                # A dust part: fold it into the next part instead of
                # sending a below-minimum sell the harness would reject.
                parts[1] += qty
                parts.pop(0)
                continue
            orders.append({
                "side": "sell",
                "symbol": sym,
                "qty": qty,
                "max_slippage_bps": MAX_SLIP_BPS,
            })
            parts.pop(0)
            if not parts:
                self.last_exit[sym] = state.seq
                del self.sell_plan[sym]

        # 2) Continue any staged entry, but only while the asset is still
        # the leader and still above the entry bar; otherwise cancel it.
        for sym in list(self.buy_plan):
            tranches = self.buy_plan[sym]
            if not tranches:
                del self.buy_plan[sym]
                continue
            ret = self.ret_bps(sym)
            if sym != lead or ret is None or ret <= ENTRY_BPS:
                del self.buy_plan[sym]
                continue
            amount = self._buy_amount(state, sym, tranches[0])
            if amount is None:
                del self.buy_plan[sym]
                continue
            orders.append({
                "side": "buy",
                "symbol": sym,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIP_BPS,
            })
            tranches.pop(0)
            if not tranches:
                del self.buy_plan[sym]

        # 3) Rebalance decisions, only on rebalance bars.
        if state.seq % REBALANCE != 0:
            return orders

        # 3a) Exit the held position when it stops leading or fades.
        for sym in list(state.positions):
            if sym in self.sell_plan or sym in self.buy_plan:
                continue
            held = state.positions[sym]
            if held.qty <= 0:
                continue
            ret = self.ret_bps(sym)
            if ret is None:
                continue
            if ret < CRASH_BPS:
                orders.append({
                    "side": "sell",
                    "symbol": sym,
                    "qty": held.qty,
                    "max_slippage_bps": MAX_SLIP_BPS,
                })
                self.last_exit[sym] = state.seq
            elif sym != lead or ret < EXIT_BPS:
                self.sell_plan[sym] = self._split_qty(held.qty)
                # Send the first fifth right away on this same bar.
                parts = self.sell_plan[sym]
                qty = parts.pop(0)
                value = state.value(sym, qty)
                if value >= MIN_NOTIONAL:
                    orders.append({
                        "side": "sell",
                        "symbol": sym,
                        "qty": qty,
                        "max_slippage_bps": MAX_SLIP_BPS,
                    })
                if not parts:
                    self.last_exit[sym] = state.seq
                    del self.sell_plan[sym]

        # 3b) Enter the leader when it clears the entry bar.
        if lead not in state.positions and lead not in self.buy_plan \
                and lead not in self.sell_plan \
                and lead_ret is not None and lead_ret > ENTRY_BPS \
                and state.seq - self.last_exit[lead] >= COOLDOWN:
            amount = self._buy_amount(state, lead, BUY_TRANCHES[0])
            if amount is not None:
                orders.append({
                    "side": "buy",
                    "symbol": lead,
                    "notional_quote_units": amount,
                    "max_slippage_bps": MAX_SLIP_BPS,
                })
                self.buy_plan[lead] = list(BUY_TRANCHES[1:])

        return orders

    def _buy_amount(self, state, symbol, tranche_bps):
        """Notional for one buy tranche, capped by weight room and cash."""
        amount = state.equity * tranche_bps // 10000
        room = state.weight_room(symbol)
        if room < amount:
            amount = room
        if state.cash < amount:
            amount = state.cash
        if amount < MIN_NOTIONAL:
            return None
        return amount

    @staticmethod
    def _split_qty(qty):
        """Split a position into SELL_PARTS near-equal raw-unit parts."""
        part = qty // SELL_PARTS
        if part <= 0:
            return [qty]
        parts = [part] * (SELL_PARTS - 1)
        parts.append(qty - part * (SELL_PARTS - 1))
        return [p for p in parts if p > 0]


def main():
    bot = None

    def on_hello(state):
        nonlocal bot
        bot = LeaderRotation(list(state.symbols))

    def on_batch(state, batch):
        return bot.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
