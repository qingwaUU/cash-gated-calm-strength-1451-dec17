# Washout Rotation — Free Solana Hourly Bars

[![make.fun bounty](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/qingwaUU/cash-gated-calm-strength-1451-dec17/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/qingwaUU/cash-gated-calm-strength-1451-dec17/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)

A long-only hourly trading bot for the make.fun `bars-replay/v1` harness
(7 Solana-ecosystem symbols: FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH,
WIF; $10,000 USDC; 72 scored hourly bars in the final window). The
strategy sits in cash until a name has actually washed out, then buys
the dip at near the maximum single-name size, because hourly strength
mean-reverts on this tape. Earlier entries added, in order: an
aged-position decaying take-profit, an idle-cash anchor sleeve in the
calmest names for slow-bleed tape, a dual-horizon anchor dip, and a
breakeven lock. This sixth entry front-loads the whole book: the
anchor sleeve starts at bar 6, may run while a fifth of equity is
invested, and may open three seats at once on a shallower dual-horizon
dip; rotation may swap a stale holding from three names held; the
shallow tier asks for a deeper dip; and the endgame is deliberately
early — entries stop at bar 60 and the book is flattened at bar 63,
because late seats pay full round-trip costs for a fraction of the
time to work and the final prints are a coin flip, not a strategy.

## Strategy

- **Entry tiers.** Deep: down 3.4% over 8 bars or 5% over 24 bars.
  Shallow: down 2.8% over 6 bars with the latest bar no longer falling.
  Candidates are ranked by bounce (the last bar's turn-up against the
  6-bar slide), deep names first.
- **Sizing.** Each seat is 24.7% of equity, just under the 25% name cap
  (a 0.3% buffer for fill drift).
  The book may reach 99% invested so four full seats fit together;
  shallow entries stop once 60% of equity is invested, reserving room
  for a deep washout that arrives later. At most 7 names are held.
- **Rotation.** A book of three or more names may sell its least-washed
  profitable holding to make room for a fresh deep candidate when the
  24-bar gap between them is wider than 2%.
- **Exits** are mechanical and tier-specific: deep takes profit at
  +3.6%, stops at -4.0%, trails 3.0% once the peak gain passes +1.2%,
  and times out after 26 bars; shallow takes profit at +1.8%, stops at
  -3.0%, trails 1.8% armed at +1.0%, and times out after 21 bars. The
  take-profit target decays with the age of the seat: from bar 18 of a
  position's life it eases by 4 basis points per extra bar, floored at
  +1.2%, banking stale winners that would otherwise round-trip. A
  breakeven lock guards the other round-trip: once a seat's peak gain
  has passed +1.2%, a fall back to +0.2% or less sells the seat rather
  than handing the bounce back to the tape. A name rests 4 bars after
  a winning exit, 6 after a losing one.
- **Anchor sleeve.** From bar 6, while at most 20% of equity is
  invested after the core entries, the sleeve may buy up to three of
  the three lowest-volatility names — ranked by the standard deviation
  of their last 24 hourly returns — on a mild dual-horizon dip (down
  0.8% over 6 bars, or down 1.0% over 12 bars, latest bar no longer
  falling), at the same full seat size. Anchor seats bank fast: take
  profit at +1.2%, stop at -1.8%, trail 1.2% armed at +0.5%, time out
  after 16 bars. The sleeve never competes with a washout seat for
  room; it only puts otherwise idle cash to work in the calm names
  while the book waits for a washout, and it starts early because
  cash deployed in hour six is worth more than cash defended in
  hour sixty.
- **Endgame.** Inside a 72-bar window nothing new opens from bar 60
  and the book is sold at bar 63, nine bars before the window ends,
  rather than riding the final bars into liquidation; on longer
  replays trading resumes after bar 71.
- **Guardrail probe.** If a quiet tape has produced fewer than 12
  orders by bar 34, the bot probes the most washed-out name with a 6%
  seat, keeping the trade count clear of the 8-trade minimum.

The bot is causal (only bars already received are used), deterministic
(no clock, no randomness, ties break by symbol name), and speaks the
`agent-fun/bars-replay/v1` NDJSON protocol on stdin/stdout using only
the Python standard library.
