// Cash-Gated Calm Strength — a long-only hourly strategy for agent-fun/bars-replay/v1.
//
// Idea in one line: only own calm strength, and only while the market as a whole is not falling.
// Cash is a position here, not a failure to trade: in a broad downtrend the bot holds at most one
// name (often none), which is how it tries to beat an equal-slice buy-and-hold of all 7 symbols
// over a 72-hour forward window — by not riding the whole universe down, and by sizing calmer
// names fuller than wild ones when it does buy.
//
// Rules (few round parameters, nothing fitted to the dev window):
//   - History: every close seen, warm-up bars included. The bot works with or without a warm-up:
//     lookbacks shrink to whatever history exists (minimum 8 closes) instead of waiting for 24.
//   - Evaluation: every 6 scored bars (seq - warmupBars divisible by 6), plus one early
//     evaluation as soon as 8 closes exist if that comes first (the no-warm-up case), so the bot
//     is not idle for the first 12 bars of a cold start.
//   - Score per symbol: trailing 24h log return (or the available span, min 7 steps) divided by
//     (hourly-return stdev * sqrt(lookback) + 0.01) — return per unit of realised wiggle, so a
//     steady climb outranks a jumpy one of the same size.
//   - Trend gate: a symbol is eligible only if close > EMA(12) and its trailing 12h return > 0.
//   - Breadth gate: if fewer than 3 of the 7 symbols have a positive 12h return, hold at most
//     1 position; otherwise hold the top 3 eligible by score. No eligible symbol means cash.
//   - Hysteresis: a held symbol that is still eligible and ranked 4th is kept instead of swapping
//     in the 3rd-ranked newcomer, to cut churn and fees.
//   - Sizing: slice = min(25% of equity, equity * 0.5 / (1 + 80 * hourlyStdev)), further capped
//     by the harness weight room and by cash on hand. Calmer symbols get a fuller slice; wild
//     ones are trimmed (the trim starts to bind once hourly stdev passes ~1.25%, roughly double
//     the dev window's median, so it only bites in genuinely disorderly conditions). Held
//     positions are never resized.
//   - Order flow: sells first; if anything was sold, the buys go on the next bar, when the
//     proceeds are actually in cash (a sell never funds a buy in the same reply).
//   - Stops, checked every bar (not only evaluation bars): exit a position whose value is >= 8%
//     below its cost, or whose close is >= 6% below its trailing 24h high close.
//   - Guardrail filler: fills are counted from batch.fills. If by scored bar 54 fewer than 8
//     trades have filled, buy $200 slices of up to 3 highest-score symbols not held (topping up
//     held ones only if fewer than 3 are unheld); if still short at scored bar 63, sell those
//     filler positions; repeat once at bars 66/69 if still short. Small slices, bounded risk,
//     but the >= 8-trade guardrail is met well before bar 72.
//   - max_slippage_bps = 100 on every order: wide enough for an hourly open gap plus pool
//     impact on a <= 25% slice, tight enough to refuse a disorderly print.
//
// Deterministic: no clock, no randomness, no environment; ties break by symbol name.

import { runBars, type BarsState, type OrderInput } from './vendor/makefun-bars.ts';

const EVAL_EVERY = 6; // scored bars between evaluations
const MIN_CLOSES = 8; // minimum closes before a symbol can be scored
const LOOKBACK = 24; // trailing return / volatility window (hours, shrinks when history is short)
const TREND_SPAN = 12; // EMA span and trend-return span (hours)
const TOP_N = 3; // positions held when breadth is healthy
const BREADTH_MIN_POSITIVE = 3; // of 7 symbols with positive 12h return, else at most 1 position
const VOL_COEF = 80; // sizing: slice fraction = min(0.25, 0.5 / (1 + VOL_COEF * hourlyStdev))
const MAX_SLICE_FRACTION = 0.25;
const STOP_COST_DROP = 0.08; // exit if value >= 8% below cost
const STOP_HIGH_DROP = 0.06; // exit if close >= 6% below trailing 24h high close
const FILLER_USD = 200; // guardrail filler slice size
const MIN_TRADES = 8;
const MAX_SLIPPAGE_BPS = 100;

/** Close history per symbol, oldest first, warm-up bars included. Prices as plain numbers. */
const closes = new Map<string, number[]>();
/** Symbols to buy on the next bar, chosen on a bar whose sells had to land first. */
let pendingBuys: string[] = [];
/** Filled trades so far, counted from batch.fills. */
let filledTrades = 0;
/** The one early (pre-bar-12) evaluation has happened. */
let earlyEvalDone = false;
/** Guardrail filler stage: 0 = not started, then buy/sell rounds advance it. */
let fillerStage = 0;
/** Symbols bought purely as filler (not held before), to sell back in the filler exit round. */
let fillerSymbols: string[] = [];

interface Scored {
  symbol: string;
  score: number;
  stdev: number;
  ret12: number;
  eligible: boolean;
}

/** Score one symbol from its close history; null when there is too little history. */
function scoreSymbol(symbol: string): Scored | null {
  const c = closes.get(symbol);
  if (c === undefined || c.length < MIN_CLOSES) return null;
  const n = c.length;
  const last = c[n - 1]!;
  if (!(last > 0)) return null;

  const look = Math.min(LOOKBACK, n - 1);
  const retLook = Math.log(last / c[n - 1 - look]!);
  const hourly: number[] = [];
  for (let i = n - look; i < n; i++) hourly.push(Math.log(c[i]! / c[i - 1]!));
  const mean = hourly.reduce((a, b) => a + b, 0) / hourly.length;
  const variance = hourly.reduce((a, b) => a + (b - mean) * (b - mean), 0) / hourly.length;
  const stdev = Math.sqrt(variance);
  const score = retLook / (stdev * Math.sqrt(look) + 0.01);

  const span12 = Math.min(TREND_SPAN, n - 1);
  const ret12 = Math.log(last / c[n - 1 - span12]!);

  // EMA(TREND_SPAN) over all closes seen; with a long warm-up it has long converged.
  const k = 2 / (TREND_SPAN + 1);
  let ema = c[0]!;
  for (let i = 1; i < n; i++) ema = c[i]! * k + ema * (1 - k);

  return { symbol, score, stdev, ret12, eligible: last > ema && ret12 > 0 };
}

/** All symbols scored, best first; ties break by symbol name so runs are byte-identical. */
function ranked(state: BarsState): Scored[] {
  const out: Scored[] = [];
  for (const { symbol } of state.hello.symbols) {
    const s = scoreSymbol(symbol);
    if (s !== null) out.push(s);
  }
  out.sort((a, b) => (b.score - a.score) || (a.symbol < b.symbol ? -1 : a.symbol > b.symbol ? 1 : 0));
  return out;
}

/** Buy orders for the given symbols, sized by the volatility-scaled slice, capped by cash/room. */
function makeBuys(state: BarsState, symbols: readonly string[], fixedUsd: number | null): OrderInput[] {
  const orders: OrderInput[] = [];
  const minNotional = BigInt(state.hello.fees.min_notional_quote_units);
  const quoteScale = state.hello.capital.quote_scale;
  let cashLeft = state.cash;
  for (const symbol of symbols) {
    if (cashLeft <= 0n) break;
    if (state.close(symbol) === null) continue;
    let slice: bigint;
    if (fixedUsd !== null) {
      slice = BigInt(Math.round(fixedUsd * 10 ** quoteScale));
    } else {
      const s = scoreSymbol(symbol);
      const fraction = Math.min(MAX_SLICE_FRACTION, 0.5 / (1 + VOL_COEF * (s?.stdev ?? 0.02)));
      slice = BigInt(Math.floor(Number(state.equity) * fraction));
    }
    const room = state.weightRoom(symbol);
    if (slice > room) slice = room;
    if (slice > cashLeft) slice = cashLeft;
    if (slice < minNotional || slice <= 0n) continue;
    orders.push({ side: 'buy', symbol, notional_quote_units: slice, max_slippage_bps: MAX_SLIPPAGE_BPS });
    cashLeft -= slice;
  }
  return orders;
}

/** Full-exit sell orders for the given held symbols. */
function makeSells(state: BarsState, symbols: readonly string[]): OrderInput[] {
  const orders: OrderInput[] = [];
  for (const symbol of symbols) {
    const p = state.positions.get(symbol);
    if (p !== undefined && p.qty > 0n) {
      orders.push({ side: 'sell', symbol, qty: p.qty, max_slippage_bps: MAX_SLIPPAGE_BPS });
    }
  }
  return orders;
}

/** Positions that hit a stop this bar. */
function stoppedSymbols(state: BarsState): string[] {
  const out: string[] = [];
  for (const [symbol, p] of state.positions) {
    const value = state.value(symbol, p.qty);
    if (p.cost > 0n && value * 100n <= p.cost * BigInt(Math.round((1 - STOP_COST_DROP) * 100))) {
      out.push(symbol);
      continue;
    }
    const c = closes.get(symbol);
    if (c !== undefined && c.length > 0) {
      const window = c.slice(-LOOKBACK);
      const high = Math.max(...window);
      if (high > 0 && c[c.length - 1]! <= high * (1 - STOP_HIGH_DROP)) out.push(symbol);
    }
  }
  return out;
}

/** One evaluation: choose the target set, sell what leaves, buy (now or next bar) what enters. */
function evaluate(state: BarsState): OrderInput[] {
  const all = ranked(state);
  const breadth = all.filter((s) => s.ret12 > 0).length;
  const maxPositions = breadth >= BREADTH_MIN_POSITIVE ? TOP_N : 1;
  const eligible = all.filter((s) => s.eligible);

  let target = eligible.slice(0, maxPositions).map((s) => s.symbol);
  // Hysteresis: keep a held, still-eligible 4th-ranked symbol over the marginal newcomer.
  if (maxPositions === TOP_N && eligible.length > TOP_N) {
    const fourth = eligible[TOP_N]!.symbol;
    if (state.positions.has(fourth)) {
      for (let i = target.length - 1; i >= 0; i--) {
        if (!state.positions.has(target[i]!)) {
          target[i] = fourth;
          break;
        }
      }
    }
  }
  target = [...new Set(target)];

  const leaving = [...state.positions.keys()].filter((s) => !target.includes(s));
  const entering = target.filter((s) => !state.positions.has(s));
  const sells = makeSells(state, leaving);
  if (sells.length > 0) {
    pendingBuys = entering; // proceeds land at the next open; buy then
    return sells;
  }
  return makeBuys(state, entering, null);
}

/**
 * Guardrail filler rounds. Returns orders when a round fires, else null.
 * Rounds: buy at scored >= 54, sell the filler at >= 63, buy again at >= 66, sell at >= 69 —
 * each only while filled trades are still below the minimum.
 */
function fillerOrders(state: BarsState, scored: number): OrderInput[] | null {
  if (filledTrades >= MIN_TRADES) return null;
  const buyRound = (stage: number): OrderInput[] | null => {
    const all = ranked(state);
    const unheld = all.filter((s) => !state.positions.has(s.symbol)).map((s) => s.symbol);
    const held = all.filter((s) => state.positions.has(s.symbol)).map((s) => s.symbol);
    const picks = [...unheld, ...held].slice(0, 3);
    if (picks.length === 0) return null;
    fillerSymbols = picks.filter((s) => !state.positions.has(s));
    fillerStage = stage;
    return makeBuys(state, picks, FILLER_USD);
  };
  const sellRound = (stage: number): OrderInput[] | null => {
    let picks = fillerSymbols.filter((s) => state.positions.has(s));
    if (picks.length === 0) {
      // Filler only topped up held names: rotate out of the smallest position instead.
      let smallest: string | null = null;
      let smallestValue: bigint | null = null;
      for (const [symbol, p] of state.positions) {
        const v = state.value(symbol, p.qty);
        if (smallestValue === null || v < smallestValue) {
          smallestValue = v;
          smallest = symbol;
        }
      }
      if (smallest !== null) picks = [smallest];
    }
    fillerSymbols = [];
    fillerStage = stage;
    return picks.length > 0 ? makeSells(state, picks) : null;
  };

  if (fillerStage === 0 && scored >= 54) return buyRound(1);
  if (fillerStage === 1 && scored >= 63) return sellRound(2);
  if (fillerStage === 2 && scored >= 66) return buyRound(3);
  if (fillerStage === 3 && scored >= 69) return sellRound(4);
  return null;
}

await runBars({
  onBatch(state, batch) {
    for (const fill of batch.fills) {
      if (fill.status === 'filled') filledTrades++;
    }
    for (const { symbol, price_scale } of state.hello.symbols) {
      const close = state.close(symbol);
      if (close === null) continue;
      const history = closes.get(symbol) ?? [];
      history.push(Number(close) / 10 ** price_scale);
      closes.set(symbol, history);
    }
    if (state.warmingUp) return [];

    const scored = batch.seq - state.warmupBars;

    // Stops first, every bar. Pending buys wait one more bar rather than compete with a stop.
    const stopped = stoppedSymbols(state);
    if (stopped.length > 0) return makeSells(state, stopped);

    // Buys deferred from an evaluation whose sells have now landed.
    if (pendingBuys.length > 0) {
      const buys = makeBuys(state, pendingBuys, null);
      pendingBuys = [];
      return buys;
    }

    const anyHistory = [...closes.values()].some((c) => c.length >= MIN_CLOSES);
    const isEvalBar = scored % EVAL_EVERY === 0 && anyHistory;
    const isEarlyEval = !earlyEvalDone && scored > 0 && scored < 12 && anyHistory;
    if (isEvalBar || isEarlyEval) {
      earlyEvalDone = true;
      const orders = evaluate(state);
      if (orders.length > 0) return orders;
      // No evaluation trades: fall through so a filler round can still fire on this bar.
    }

    return fillerOrders(state, scored) ?? [];
  },
});
