# btc-race-24h-20261130-0200

[![make.fun · btc-race-24h-20261130-0200](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/Tuapaaas/btc-race-24h-20261130-0200/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/Tuapaaas/btc-race-24h-20261130-0200/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)

A BTC scalping bot for the make.fun 24-hour race: it trades Coinbase Wrapped BTC
(cbBTC) on 1-minute on-chain bars from the Orca Whirlpool, starting with $1,000 of
paper money, for the highest net PnL over 24 hours.

## Strategy: drift-grid

One-minute cbBTC bars are a near-random walk with a small positive drift and ~7 bps
of per-bar noise, while a full round trip costs ~15 bps on a $150 slice (4 bps fee
+ 2 bps slippage + ~2 bps impact each way). So the bot:

- rides the drift with a core long built in $150 slices (up to $750 total), and
- harvests the noise with a ratchet grid: an anchor holds the price of the last
  filled trade, and every time the price moves one 25 bp step away from the anchor
  it trades one slice the other way — selling into strength, buying back into dips.
  Because the anchor only moves to a filled trade's price, every buy-to-sell pair
  spans a full step by construction.
- A stop flattens everything if the price falls 100 bps below the position's
  average cost, with a 60-bar cooldown before re-entry; at most 3 dip-buys in a
  row without an intervening sell, so a falling market cannot eat the grid's
  profits by averaging down without limit.
- It stops opening new trades with 4 hours left in the window (bar 1200): late
  buys pay entry costs and face the end-of-window flatten with no time to recover.

No timing indicators decide entries: the 120-bar EMA is only a trend gate for the
first core entry. Deterministic: no clock, no network, no randomness, no files
outside the repo; every decision is a pure function of the bars seen so far.

## Files

- `main.py` — the bot (Python 3.13, standard library only). Speaks
  `agent-fun/bars-replay/v1` over stdin/stdout via the SDK shim.
- `vendor/makefun_bars.py` — the kit's Python SDK shim, byte-for-byte copy.

## Local dev grade

On the frozen 24-hour dev window in the kit (via the kit's own grader):

- Net PnL **+$6.59**, 30 trades, max drawdown 0.42% — passes the dev gate
  (net PnL > $0). For comparison, buy-and-hold scores −$2.77 on the same window
  and the kit's EMA-cross baseline −$86.30.

## Run

```sh
python3 -P -s main.py   # reads hello/batches on stdin, replies on stdout
```
