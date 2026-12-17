# Senja Kestrel Rotator

[![make.fun bounty](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/mbahjito087-stack/u-kestrel-forge-free-solana-hourly-cf30086b/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/mbahjito087-stack/u-kestrel-forge-free-solana-hourly-cf30086b/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)

Entry for the make.fun bounty **Free Solana Hourly Bars Sprint II: 72h Net PnL
(10 Paid Places)** — a long-only paper-trading bot on hourly Solana bars
(FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF), scored on net PnL over a
72-hour forward window, and only prize-eligible above the buy-and-hold
baseline.

## Strategy

Regime-gated cross-sectional momentum, in one deterministic stdlib-only
Python file speaking the `agent-fun/bars-replay/v1` line protocol:

- Each symbol is scored by its 3/6/12/24-hour momentum divided by recent
  hourly volatility (risk-adjusted trend), with a 12h-EMA trend filter.
- The median 12h/24h return across the universe sets total exposure:
  near-full (97%) in a broad uptrend, 65% / 20% as the tape weakens, and an
  8% probe in a broad downtrend — cash is the hedge that can beat
  buy-and-hold in a falling market.
- The book holds the top four qualifying symbols, sized inverse to
  volatility under the 24% per-symbol cap. Held symbols qualify on a weaker
  bar than fresh entries (hysteresis) so ranking wobbles don't pay two fees.
- Rebalancing runs every twelve bars and only past 3% of equity drift;
  idle cash after a rotation is topped up sooner. A volatility-scaled
  trailing stop (3–6%) is checked every bar, with a six-bar cooldown before
  a stopped symbol can re-enter. A late-window safeguard keeps the trade
  count above the 8-trade guardrail even in a cash-heavy tape.

Dev-window grade-local (process driver): net PnL −177.56 USDC on 10,000
USDC paper capital, 51 trades, max drawdown 2.15%, guardrails met — the dev
tape fell about 8.6% equal-weighted, so the defensive exposure is what
carries the margin over buy-and-hold there.

## Run

The grader runs it as `python3 main.py`; it reads `hello` / `batch` /
`done` JSON lines on stdin and answers each batch with one `reply` line of
orders on stdout. No dependencies, no network, no clock, no randomness.

To grade locally with the competition kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <this-repo> --driver docker
```

## License

MIT — see [LICENSE](LICENSE).

New to make.fun? Join with my referral: https://make.fun/r/2behakk4
