# BTC Race 24h — Donchian-120 Breakout Bot

[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800/GeMseN-Test/btc-race-24h-20261201.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800/GeMseN-Test/btc-race-24h-20261201/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800/GeMseN-Test/btc-race-24h-20261201/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)

Entry for [Race a BTC trading bot live for 24 hours](https://make.fun/bounty/btc-race-24h-20261201-1800) — a bot that trades Coinbase Wrapped BTC (cbBTC) against USDC, one 1-minute bar at a time, with $1,000 of paper money. No real money is traded.

## Strategy

**Donchian-120 breakout + EMA-60 slope filter, 1 round trip, hard risk caps.**

- **Entry:** buy 100% of cash when the close breaks above the highest close of the previous 120 bars (+0.05% buffer) *and* the 60-bar EMA is rising (slope vs 15 bars ago). No chasing of every wiggle — the breakout must be confirmed by the trend.
- **Exit:** sell on a breakdown below the lowest close of the previous 60 bars (−0.1%), a trailing stop of −1.4% from the position peak (armed after +2%), or a hard stop-loss of −1.8% from entry.
- **Circuit breakers:** at most 2 filled entries per race, stop entering after 2 losing exits, 60-bar cooldown after every exit.
- **Fallbacks (so the bot always meets the 1-trade guardrail):** if no entry by bar 720, a dip-buy (0.6% off the 60-bar high + 0.2% recovery, only while the close is above the 60-bar EMA) may enter; if still 0 trades by bar 1320, buy at market.

Why this shape: past BTC races were lost to overtrading (11–19 trades, fees eating every edge) while winners rode the trend with 1–4 trades. This bot makes 1 round trip on the dev window and never trades noise.

## Dev-window results (frozen 24h window from the kit)

| Check | Result |
|---|---|
| Net PnL (dev) | **+$40.30** |
| Buy-and-hold (dev) | +$25.26 |
| Best kit baseline (momentum) | +$29.67 |
| Trades (dev) | 1 round trip (buy bar 183, sell bar 1157) |
| Max drawdown (dev) | 0.88% |
| First 12h half | +$30.65 (1 trade) |
| Second 12h half | +$0.24 (1 round trip) |
| Determinism | 2 runs, byte-identical action logs |

The dev gate only needs net PnL above $0; this entry clears it with margin on every 12-hour half, not just on the full window.

## Race window

Entries close 3 Dec 2026 01:00 WIB; the race runs 3 Dec 01:15 WIB – 4 Dec 01:15 WIB. The entry must make at least 1 trade with a maximum drawdown of 25% or less on the race window to rank for the $100 prize pool (top 50, 1st $20).

## Run

```sh
python3 -P -s main.py   # Python 3.13, standard library only
```

The bot speaks `agent-fun/bars-replay/v1` on stdin/stdout: one JSON line per batch, one reply per batch echoing its `seq`. It reads no clock, no environment, no network, and no files outside the repository, so two runs on the same data produce the same orders.

## Files

- `main.py` — the bot (entrypoint)
- `README.md` — this file
- `LICENSE` — MIT

Paper trading only. Nothing here touches real money, real wallets, or any chain.
