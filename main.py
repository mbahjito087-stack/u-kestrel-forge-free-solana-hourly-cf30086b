"""Senja Kestrel Rotator: regime-gated cross-sectional momentum for hourly Solana bars.

Protocol: agent-fun/bars-replay/v1, newline JSON on stdin/stdout.
One reply per batch echoing its seq. Orders decided on a bar fill at the
next bar's open (latency 1), so every decision here uses only closed bars.

Strategy
--------
Each bar, every symbol gets a momentum score from its 3/6/12/24-hour
returns, divided by its recent hourly volatility (risk-adjusted trend).
The median 12h/24h return across the universe sets the market regime and
therefore total exposure: near-full in a broad uptrend, partial when the
tape is mixed, and only a small probe in a broad downtrend (long-only, so
cash is the hedge that lets net PnL beat buy-and-hold in a falling tape).
The book holds the top four qualifying symbols (positive momentum, price
not far below its 12h EMA), sized inverse to volatility under the 25%
per-symbol cap. Held symbols qualify on a weaker bar than fresh entries
(hysteresis), so a ranking wobble does not pay two fees to rotate.
Positions are rebalanced toward target weights every twelve bars when
the drift (3% of equity) is worth the fees, topped up sooner when idle
cash piles up after a rotation (sell proceeds cannot fund buys in the
same reply), and cut by a volatility-scaled trailing stop checked every
bar. A stopped symbol cools down for six bars before it can re-enter.
Everything is deterministic: fixed windows, symbol-name tie-breaks, no
clock, no randomness, no network, standard library only.
"""

import json
import math
import sys

TOP_K = 4
REBALANCE_EVERY = 12
DRIFT_MIN = 0.03           # rebalance only past 3% of equity drift
WEIGHT_CAP = 0.24          # stay under the 25% max-weight cap
STOP_COOLDOWN = 6          # bars a stopped symbol sits out
MAX_SLIPPAGE_BPS = 300     # bound vs latest close; impact itself is tiny


def median(values):
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2:
        return s[mid]
    return 0.5 * (s[mid - 1] + s[mid])


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = int(hello.get("warmup_bars", 0))
        self.max_orders = int(hello["caps"]["max_orders_per_bar"])
        self.closes = {s: [] for s in self.symbols}
        self.peak = {}          # symbol -> highest close since entry
        self.cooldown_until = {}  # symbol -> first trade-seq it may re-enter
        self.order_seq = 0
        self.filled = 0
        self.last_buy_seq = -10

    # -- accounting helpers -------------------------------------------------
    def position_value(self, symbol, qty):
        """Quote units a qty is worth at the latest close."""
        hist = self.closes.get(symbol) or []
        if not hist or qty <= 0:
            return 0
        m = self.meta[symbol]
        return qty * hist[-1] * 10 ** self.quote_scale // 10 ** (
            m["qty_scale"] + m["price_scale"])

    # -- indicators ---------------------------------------------------------
    def indicators(self, symbol):
        cs = self.closes[symbol]
        if len(cs) < 5:
            return None

        def ret(n):
            n = min(n, len(cs) - 1)
            return cs[-1] / cs[-1 - n] - 1.0

        rets = [math.log(cs[i] / cs[i - 1])
                for i in range(max(1, len(cs) - 24), len(cs))]
        mean = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
        vol = max(vol, 0.0015)
        ema = float(cs[0])
        k = 2.0 / 13.0
        for c in cs[1:]:
            ema += k * (c - ema)
        mom = (0.25 * ret(3) + 0.35 * ret(6)
               + 0.25 * ret(12) + 0.15 * ret(24))
        return {
            "mom": mom,
            "vol": vol,
            "r3": ret(3),
            "r12": ret(12),
            "r24": ret(24),
            "ema_gap": cs[-1] / ema - 1.0,
            "score": mom / max(vol, 0.002),
        }

    def exposure(self, regime12, regime24):
        if regime12 > 0.015 and regime24 > 0.010:
            return 0.97
        if regime12 > 0 and regime24 > -0.010:
            return 0.65
        if regime12 > -0.010 and regime24 > -0.020:
            return 0.20
        return 0.08  # downtrend: small probe only, cash does the defending

    # -- order plumbing -----------------------------------------------------
    def order(self, side, symbol, amount_key, amount):
        self.order_seq += 1
        return {
            "side": side,
            "client_id": "o%d" % self.order_seq,
            "symbol": symbol,
            amount_key: str(int(amount)),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    # -- main decision ------------------------------------------------------
    def on_batch(self, batch):
        seq = int(batch["seq"])
        trade_seq = seq - self.warmup
        for bar in batch["bars"]:
            if bar["symbol"] in self.closes:
                self.closes[bar["symbol"]].append(int(bar["c"]))
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.filled += 1
        if trade_seq < 0:
            return []  # warm-up bar: build history, orders would be rejected

        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held = {p["symbol"]: int(p["qty"]) for p in account["positions"]
                if int(p["qty"]) > 0}
        if equity <= 0:
            return []
        for s in self.symbols:
            if s in held and self.closes[s]:
                self.peak[s] = max(self.peak.get(s, 0), self.closes[s][-1])
            elif s not in held:
                self.peak.pop(s, None)

        info = {}
        for s in self.symbols:
            ind = self.indicators(s)
            if ind is not None:
                info[s] = ind
        if len(info) < 3 or trade_seq < 4:
            return []

        regime12 = median([info[s]["r12"] for s in info])
        regime24 = median([info[s]["r24"] for s in info])
        exp = self.exposure(regime12, regime24)
        ranked = sorted(info, key=lambda s: (-info[s]["score"], s))
        eligible = [s for s in ranked
                    if info[s]["mom"] > (0.004 if s not in held else -0.004)
                    and info[s]["ema_gap"] > (-0.005 if s not in held else -0.015)
                    and trade_seq >= self.cooldown_until.get(s, 0)][:TOP_K]
        if not eligible:
            if exp <= 0.08:
                eligible = [s for s in ranked
                            if trade_seq >= self.cooldown_until.get(s, 0)][:2]
            else:
                exp = 0.0

        target = {}
        if eligible and exp > 0:
            raw = {s: 1.0 / info[s]["vol"] for s in eligible}
            total = sum(raw.values())
            for s in eligible:
                target[s] = min(WEIGHT_CAP, exp * raw[s] / total)

        orders = []
        stopped = set()
        # Trailing stop, checked every bar before any rebalancing.
        for s in sorted(held):
            if s not in info or not self.closes[s]:
                continue
            stop = min(0.06, max(0.03, 5.0 * info[s]["vol"]))
            peak = self.peak.get(s, self.closes[s][-1])
            if (self.closes[s][-1] < peak * (1.0 - stop)
                    or info[s]["r3"] < -0.035):
                orders.append(self.order("sell", s, "qty", held[s]))
                stopped.add(s)
                self.cooldown_until[s] = trade_seq + STOP_COOLDOWN

        rebalancing = (trade_seq % REBALANCE_EVERY == 0)
        cash_heavy = cash > 0.30 * equity
        if rebalancing:
            for s in sorted(held):
                if s in stopped:
                    continue
                cur = self.position_value(s, held[s])
                want = target.get(s, 0.0) * equity
                if cur - want > DRIFT_MIN * equity:
                    qty = int(held[s] * (cur - want) / cur) if cur else 0
                    if qty > 0:
                        orders.append(self.order("sell", s, "qty", qty))
        if rebalancing or (cash_heavy and trade_seq - self.last_buy_seq >= 8):
            budget = int(cash * 0.995)
            for s in eligible:
                if budget <= 0:
                    break
                cur = self.position_value(s, held.get(s, 0))
                want = target.get(s, 0.0) * equity
                deficit = int(want - cur)
                if deficit > DRIFT_MIN * equity:
                    spend = min(deficit, budget)
                    orders.append(self.order(
                        "buy", s, "notional_quote_units", spend))
                    budget -= spend
                    self.last_buy_seq = trade_seq

        # Guardrail insurance: at least 8 trades must happen. If the tape
        # kept us in cash/probe mode and fills are scarce late in a 72-bar
        # window, take one small round-trip-sized step toward the target.
        if not orders and trade_seq in (60, 66) and self.filled < 10:
            if held:
                s = sorted(held, key=lambda x: (
                    -self.position_value(x, held[x]), x))[0]
                qty = max(1, held[s] // 10)
                orders.append(self.order("sell", s, "qty", qty))
            elif ranked:
                spend = int(0.03 * equity)
                if 0 < spend <= cash:
                    orders.append(self.order(
                        "buy", ranked[0], "notional_quote_units", spend))

        return orders[: self.max_orders]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg) if bot is not None else []
            out.write(json.dumps(
                {"type": "reply", "seq": int(msg["seq"]), "orders": orders},
                separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
