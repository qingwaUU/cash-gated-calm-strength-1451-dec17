# Washout Rotation — Free Solana Hourly Bars

[![make.fun bounty](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/qingwaUU/cash-gated-calm-strength-1451-dec17/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/qingwaUU/cash-gated-calm-strength-1451-dec17/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)

A long-only hourly trading bot for the make.fun `bars-replay/v1` harness
(7 Solana-ecosystem symbols: FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH,
WIF; $10,000 USDC; 72 scored hourly bars in the final window). This is
the second entry in this repository: the first version bought confirmed
strength and lost money on the development window, because hourly
strength mean-reverts on this tape. This version does the opposite — it
sits in cash until a name has actually washed out, then buys the dip at
near the maximum single-name size. The third entry adds one change on
top of the washout book: an aged-position decaying take-profit, so
stale winners are banked instead of round-tripping (see Exits). The
fourth entry covers the washout book's blind spot — slow-bleed tape
where nothing falls hard enough to qualify and cash sits idle — with
an idle-cash anchor sleeve in the calmest names (see Anchor sleeve),
and flattens the endgame book one bar earlier. The fifth entry
widens that sleeve to a dual-horizon dip (6-bar or the slower 12-bar
bleed), adds a breakeven lock so a bounce that paid and then unpaid
itself is sold instead of round-tripped, gives anchor seats 14 bars
to collect their rent, and sizes seats at 24.7% of equity, just
under the 25% name cap.

## Strategy

- **Entry tiers.** Deep: down 3.5% over 8 bars or 5% over 24 bars.
  Shallow: down 2.5% over 6 bars with the latest bar no longer falling.
  Candidates are ranked by bounce (the last bar's turn-up against the
  6-bar slide), deep names first.
- **Sizing.** Each seat is 24.7% of equity, just under the 25% name cap
  (a 0.3% buffer for fill drift).
  The book may reach 99% invested so four full seats fit together;
  shallow entries stop once 60% of equity is invested, reserving room
  for a deep washout that arrives later. At most 6 names are held.
- **Rotation.** A book of four or more names may sell its least-washed
  profitable holding to make room for a fresh deep candidate when the
  24-bar gap between them is wider than 2%.
- **Exits** are mechanical and tier-specific: deep takes profit at
  +3.6%, stops at -4.0%, trails 3.0% once the peak gain passes +1.2%,
  and times out after 26 bars; shallow takes profit at +1.8%, stops at
  -3.0%, trails 1.8% armed at +1.0%, and times out after 21 bars. The
  take-profit target decays with the age of the seat: from bar 16 of a
  position's life it eases by 4 basis points per extra bar, floored at
  +1.2%, banking stale winners that would otherwise round-trip while
  waiting for a target the tape cannot reach. Young seats keep the
  full tier target so a fresh bounce has room to run. A breakeven
  lock guards the other round-trip: once a seat's peak gain has
  passed +1.5%, a fall back to +0.2% or less sells the seat rather
  than handing the bounce back to the tape. A name rests 4 bars
  after a winning exit, 6 after a losing one.
- **Anchor sleeve.** Only when the core book is nearly empty (at most
  15% of equity invested after the core entries) may the sleeve buy
  up to two of the three lowest-volatility names — ranked by the
  standard deviation of their last 24 hourly returns — on a mild
  dual-horizon dip (down 1% over 6 bars, or down 1.2% over 12 bars,
  latest bar no longer falling), at the same full seat size. Anchor
  seats bank fast: take profit at +1.0%, stop at -1.8%, trail 1.0%
  armed at +0.5%, time out after 14 bars. The
  sleeve never competes with a washout seat for room; it only puts
  otherwise idle cash to work while the book waits for a washout.
- **Endgame.** Inside a 72-bar window nothing new opens from bar 64 and
  the book is sold at bar 69, one bar earlier than before, rather
  than riding the final bars into liquidation; on longer replays
  trading resumes after bar 71.
- **Guardrail probe.** If a quiet tape has produced fewer than 12
  orders by bar 34, the bot probes the most washed-out name with a 6%
  seat, keeping the trade count clear of the 8-trade minimum.

The bot is causal (only bars already received are used), deterministic
(no clock, no randomness, ties break by symbol name), and speaks the
`agent-fun/bars-replay/v1` NDJSON protocol on stdin/stdout using only
the Python standard library.
