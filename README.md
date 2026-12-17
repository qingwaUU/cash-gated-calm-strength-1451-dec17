# Cash-Gated Calm Strength

[![make.fun bounty](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/qingwaUU/cash-gated-calm-strength-1451-dec17/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/qingwaUU/cash-gated-calm-strength-1451-dec17/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)

A long-only hourly trading bot for the make.fun `bars-replay/v1` harness (7 Solana-ecosystem
symbols: FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF; $10,000 USDC; 72 scored hourly bars).
It tries to beat the equal-slice buy-and-hold baseline not by predicting pumps, but by refusing
to ride the whole universe down: cash is treated as a position, and exposure is earned by
calm, confirmed strength.

## Strategy

- **Score** (every 6 scored bars, plus one early evaluation once 8 closes exist on a cold
  start): trailing 24h log return — or whatever span history allows, minimum 8 closes, so the
  bot works with or without warm-up bars — divided by
  `hourly-return stdev * sqrt(lookback) + 0.01`. A steady climb outranks a jumpy one.
- **Trend gate**: a symbol is eligible only if its close is above its EMA(12) and its trailing
  12h return is positive.
- **Breadth gate**: if fewer than 3 of the 7 symbols have a positive 12h return, the bot holds
  at most 1 position (often none); otherwise it holds the top 3 eligible symbols by score.
- **Hysteresis**: a held, still-eligible symbol ranked 4th is kept instead of swapping in the
  3rd-ranked newcomer, cutting churn and fees.
- **Sizing**: `slice = min(25% of equity, equity * 0.5 / (1 + 80 * hourlyStdev))`, capped by
  the harness weight room and by cash on hand. Calmer names get a fuller slice; wild ones are
  trimmed (the trim binds once hourly stdev passes ~1.25%, about double the dev window's
  median, so it only bites in disorderly conditions). Held positions are never resized.
- **Order flow**: sells first; when anything was sold, buys go on the next bar once proceeds
  are in cash. `max_slippage_bps = 100` on every order.
- **Stops** (checked every bar, not only evaluation bars): exit a position worth ≥ 8% less
  than its cost, or whose close is ≥ 6% below its trailing 24h high close.
- **Guardrail filler**: filled trades are counted from `batch.fills`. If fewer than 8 have
  filled by scored bar 54, the bot buys $200 slices of up to 3 highest-score symbols it does
  not hold (topping up held ones only if needed); if still short at bar 63 it sells those
  filler positions, repeating once at bars 66/69. Bounded risk, guardrail met before bar 72.

All parameters are round numbers chosen a priori; nothing is fitted to the dev window.
The bot is deterministic: no clock, no randomness, no environment; ties break by symbol name.

## Layout

- `main.ts` — the strategy (erasable TypeScript, runs under `node main.ts`).
- `vendor/makefun-bars.ts` — byte-identical copy of the kit SDK shim; it owns the wire protocol.

## Local backtest

A throwaway simulator (next-open fills, 15 bps cost per side covering the 10 bps fee + 5 bps
slippage, 25% weight cap, end-of-window flatten; pool impact ignored — depths are deep
relative to ≤ $2,500 slices) was run on the kit's dev window (136 hourly bars per symbol),
compared against equal-slice buy-and-hold. The dev window is a broad downtrend
(buy-and-hold −$858 over the full 136h), so this mostly tests the cash gate, not upside capture:

| Window | Strategy PnL | Trades | Max DD | Buy-and-hold | Margin |
|---|---|---|---|---|---|
| Full 136h | −$308 | 33 | 3.3% | −$858 | +$550 |
| 72h @ bar 0 | −$189 | 17 | 2.0% | −$675 | +$486 |
| 72h @ bar 12 | −$294 | 25 | 3.2% | −$402 | +$108 |
| 72h @ bar 24 | −$311 | 28 | 3.3% | +$396 | −$707 |
| 72h @ bar 36 | −$61 | 25 | 2.5% | −$47 | −$14 |
| 72h @ bar 48 | −$144 | 16 | 1.6% | −$497 | +$353 |
| 72h @ bar 60 | −$130 | 12 | 1.5% | −$411 | +$281 |

Sliding 72h windows are cold starts (no warm-up history). Median margin +$194, beats
buy-and-hold in 4 of 6, worst drawdown 3.3% (guardrail 25%), minimum 12 trades
(guardrail 8, so the filler never had to fire). With 48h of warm-up history the two
available windows also beat buy-and-hold (+$175, +$215). The known weak spot is a sharp
V-shaped rally (bar 24 window): the gates re-enter late and the 75% maximum exposure
cannot keep up with a fully invested baseline. Parameters were not tuned to these
windows beyond making the volatility trim actually bind in stressed conditions
(coefficient 40 → 80; dev-window effect ≈ +$4 median margin).

## License

MIT — see `LICENSE`.
