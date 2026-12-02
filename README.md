# stocks-race-24h-20261202-0400-v2

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400-v2)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Wahyupurnomoaji21/stocks-race-24h-20261202-0400-v2/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400-v2)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Wahyupurnomoaji21/stocks-race-24h-20261202-0400-v2/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400-v2)

Leader Rotation v2 for make.fun's "Race a tokenized stock trading bot live
for 24 hours" bounty ($100 in USDC, top 50). It trades four xStocks
(NVDAX, QQQX, SPYX, TSLAX) against USDC on 1-minute on-chain bars, starting
with $1,000 of paper money, long only, no leverage.

## Strategy

Scouting the frozen dev window showed that 1-minute xStock bars are mostly
noise: a typical 1-minute move is under 10 bps while a full round trip
costs about 42 bps (10 bps fee + 5 bps slippage + price impact each way).
Fast momentum, dip-buying, washout entries and capitulation bounces were
all tested offline on the dev window and lose money after costs — the
bounce after a sharp 30-bar drop averages only ~+42 bps before costs, and
30-bar momentum does not persist (forward returns after a +60 bps 30-bar
rise average ~0). The money sits in one or two slow multi-hour regime
moves per day (NVDAX ran +490 bps trough-to-peak on the dev window), so
this bot trades rarely and only on relative strength.

Every 30 bars the bot ranks all four assets by trailing 120-bar return and
holds ONLY the single strongest one, at 50% of equity, when its 120-bar
return is above +50 bps. It sells when the leader changes, when the held
leader's 120-bar return fades below +20 bps, or immediately when it drops
below −50 bps (crash exit). The 30-bar rebalance gate is a deliberate
noise filter: re-checking every bar churns the bot through every 1-minute
whipsaw (verified offline: entry-every-bar loses money on this window).

Entries and exits are staged in tranches: 10% of equity per bar on the way
in (5 bars to full size), one fifth of the position per bar on the way out.
Staging cuts per-fill price impact (each bar's pool starts fresh). After a
full exit the symbol rests for 30 bars before it may enter again.

## Dev window results (grade-local, kit harness)

| Item | Value |
|---|---|
| Net PnL | **+$14.25** |
| Trades | **16** (2 round trips, win rate 1.00) |
| Max drawdown | **1.06%** |
| Fees | $2.03 |
| Net PnL at 2x fees | **+$12.21** |
| 90% bootstrap interval | **0.00 .. +28.50** |
| Guardrails (dev) | trades < 20 — NOT met on the dev window |
| Determinism | action_log_sha256 identical across 2 runs |
| Stress, per 240-bar block (equity slice) | 0.00 / +16.44 / −4.15 / +1.95 / 0.00 / 0.00 (median **+$0.00**) |
| Surrogate (BTC 4h kit) | −$2.35 (0.24%, no blow-up) |

Honest assessment: this bot beats the v1 entry's dev PnL (+$13.50) by
$0.75 and improves the bootstrap lower bound (−$0.28 → $0.00), but it does
NOT meet the v2 targets (dev PnL > $25, stress median > +$0.19, ≥20
trades). Extensive offline testing (~20 strategy families: fast/slow
momentum, rotation windows 60–240, dip/washout/capitulation entries,
multi-hold, pullback sleeves) shows the dev window's robust, causal alpha
tops out around $14–16 — the $25 target would need near-oracle timing on
the NVDAX trough-to-peak swing, which does not transfer to an unseen race
window. This entry is kept as a documented rebuild, not submitted as the
final entry.

The bot is deterministic: no clock, no network, no randomness — every
decision is an integer function of the bars seen so far. Python 3.13,
standard library only; the protocol shim is vendored byte-identical from
the kit under `vendor/`.

## Layout

- `main.py` — the bot (agent-fun/bars-replay/v1 over stdin/stdout)
- `vendor/makefun_bars.py` — the kit's Python SDK shim, byte-identical
- `LICENSE` — MIT
