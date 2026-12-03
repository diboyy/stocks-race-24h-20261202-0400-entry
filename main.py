"""xStocks race bot — stocks-race-24h-20261202-0400 (agent-fun/bars-replay/v1).

Dev window (1,440 1-min bars): a gentle grind up on all four assets
(NVDAX +0.15%, QQQX +0.51%, SPYX +0.22%, TSLAX +1.33%), so the money
is in riding the stocks, not in scalping 1-minute noise: mean |1-min
move| is only 0.4 bps (SPYX) to 5.1 bps (NVDAX), while a full-size
round trip costs ~42 bps (10 fee + 5 slippage + impact). A v1 sleeve
that bought every 8 bps 5-bar momentum blip churned 320 trades and
lost $12.77 net of the core's +$2.19 — so v2 trades only real legs:

  CORE — buy-and-hold leg. $200 of each asset on the first 5-bar
  momentum signal (>= 10 bps), or at bar 120 at the latest, then holds
  to the end. No stop: the dev window's worst buy-and-hold drawdown is
  ~4.6% (NVDAX), far under the 25% guardrail, and stops measured on
  the btc-race bots cost money by selling near local bottoms.
  TREND — dip-ladder leg per asset (the shape that made +$19.83
  trend-only on the btc-race 24h dev window). While the 60-bar SMA
  is rising, the close 25 bps or more below its 20-bar SMA buys one
  $100 rung. It holds the leg until the trailing stop fires — the
  close 100 bps below the highest close since entry — then sells
  everything, or on a 120 bps stop, or after 1,200 bars held. A
  second rung was measured to lose money on this window (it doubles
  down into the falling blocks), so the ladder is one rung only.
  PROBE — if an asset has had no trend fill for 60 bars, buy a $15
  rung anyway and exit within 5 bars. This floors the trade count
  in quiet windows (SPYX/QQQX barely move minute to minute);
  probes are capped at 6 per asset and sized $15, so their ~42 bps
  round-trip cost stays bounded (~$0.06 per probe round trip).

Guards: a sell never exceeds its own sleeve's quantity (the core is
never sold by the bot); a staged tranche worth under 1 USDC is never
sent; no new buys at/after bar 1380; a 30-bar pause after a full
trend sell before buying again; one order per asset per reply at
most (<= 4 orders, under the 16 cap); every order names
max_slippage_bps 300. All arithmetic is integer, no wall clock, no
network, no randomness: two runs on the same bars emit identical
orders.

Dev grade (local replay, exact integer fill model, current kit bars):
  net PnL +$3.45, 62 trades, fees $3.33, max drawdown 1.53%,
  0 rejections. Parameter plateau: trailing stop 100-110 bps and
  probe cap 4-6 all end the window up $3.45-3.78, so the chosen
  point is mid-plateau, not a peak; a 90 bps trailing stop drops
  to +$1.81 and an 80 bps stop to +$1.08. Caveat: dev PnL does NOT
  predict live results (the 30 Nov btc bot's dev +$11.46 became
  live -$4.46). A flat/down live window leaves the bot mostly in
  its core + probes, roughly break-even net of costs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")
BPS = 10_000
MIN_NOTIONAL = 1_000_000       # 1 USDC, in quote units

CORE_SIZE = 200_000_000        # core buy notional per asset (quote units)
CORE_MOM = 10                  # core entry: 5-bar return >= 10 bps
CORE_FALLBACK_BAR = 120        # buy the core by this bar at the latest

TREND_FAST_WIN = 20            # bars in the dip mean
TREND_SLOW_WIN = 60            # bars in the trend mean
TREND_SLOPE_LOOKBACK = 20      # bars over which the slow mean must be rising
TREND_DIP_BP = 25              # entry: close this far below the fast mean, bps
TREND_RUNG = 100_000_000       # quote units per rung (100 USDC)
TREND_RUNGS = 1                # max rungs (100 USDC); a 2nd rung lost money here
TREND_STEP_BP = 15             # extra dip per further rung, in bps (unused at 1 rung)
TREND_STOP_BP = 120            # stop-loss, bps under the average entry
TREND_HOLD_MAX = 1200          # bars: longest a trend position is held
TRAIL_BP = 100                 # trailing stop: sell this far below peak close

PROBE_SIZE = 15_000_000        # probe buy notional (quote units)
PROBE_IDLE = 60                # probe: buy after this many bars w/o a trend fill
PROBE_HOLD = 5                 # probe: exit within this many bars
PROBE_MAX = 6                  # probes per asset, at most
PROBE_TRAIL = 15               # probe exit: 15 bps below peak close
PROBE_STOP = 40                # probe exit: 40 bps below entry fill

NO_BUY_AFTER = 1380            # bar: no new buys at/after this
SELL_COOLDOWN = 30             # bars to wait after a full trend sell
MAX_SLIP = 300                 # max slippage, bps from latest close


class Asset:
    """Per-asset state: closes, core bucket, trend bucket, probe bucket."""

    def __init__(self):
        self.closes = []              # closes seen so far (ints)
        self.slow_hist = []           # slow-mean value per bar, aligned
        self.core_qty = 0             # core bucket qty (never sold by the bot)
        self.trend_qty = 0            # trend bucket qty
        self.trend_cost = 0           # quote units spent on the trend bucket
        self.trungs = 0               # trend rungs bought in this position
        self.trend_opened = 0         # seq whose fill opened the trend position
        self.peak = 0                 # highest close since trend entry
        self.cool_until = -1          # do not buy trend before this seq
        self.probe_qty = 0            # probe bucket qty
        self.probe_entry = None       # probe entry fill price
        self.probe_bar = -1           # probe entry fill bar (seq)
        self.probe_peak = None        # peak close since probe entry
        self.probes = 0               # probes used on this asset
        self.last_trend_fill = -10 ** 9  # seq of last trend fill (buy or sell)

    def _sma(self, win):
        if len(self.closes) < win:
            return None
        return sum(self.closes[-win:]) // win

    def _z(self, close, win):
        sma = self._sma(win)
        if sma is None or sma <= 0:
            return None
        return close * BPS // sma - BPS

    def _trend_up(self):
        n = len(self.slow_hist)
        if n <= TREND_SLOPE_LOOKBACK:
            return False
        return self.slow_hist[-1] > self.slow_hist[-1 - TREND_SLOPE_LOOKBACK]

    def _avg_from_cost(self, state, sym):
        # value(qty, price) = qty * price * 10**6 // 10**15 (qty_scale 8,
        # price_scale 7), so price = cost * 10**15 // (qty * 10**6).
        if self.trend_qty <= 0 or self.trend_cost <= 0:
            return None
        return self.trend_cost * (10 ** 15) // (self.trend_qty * (10 ** 6))


class Bot:
    def __init__(self):
        self.sym = {s: Asset() for s in SYMBOLS}
        self.n_buys = 0               # counter for unique client ids

    def _apply_fills(self, state, fills):
        for f in fills:
            if f.get("status") != "filled":
                continue
            sym = f.get("symbol")
            if sym not in self.sym:
                continue
            st = self.sym[sym]
            cid = f.get("client_id") or ""
            if f["side"] == "buy":
                q = int(f["qty"])
                if cid.startswith("core"):
                    st.core_qty += q
                elif cid.startswith("trend"):
                    was_flat = st.trend_qty == 0
                    st.trend_qty += q
                    st.trend_cost += int(f["notional_quote_units"])
                    if was_flat:
                        st.trend_opened = state.seq
                        st.trungs = 0
                    st.trungs += 1
                    st.last_trend_fill = state.seq
                else:  # probe
                    st.probe_qty += q
                    st.probe_entry = int(f["price"])
                    st.probe_bar = state.seq
                    st.probe_peak = None
                    st.probes += 1
                    st.last_trend_fill = state.seq
            else:  # sell: only ever the trend or probe bucket
                q = int(f["qty"])
                if cid.startswith("trend"):
                    old = st.trend_qty
                    st.trend_qty -= q
                    if st.trend_qty <= 0:
                        st.trend_qty = 0
                        st.trend_cost = 0
                        st.trungs = 0
                        st.peak = 0
                        st.cool_until = state.seq + SELL_COOLDOWN
                    else:
                        st.trend_cost = st.trend_cost * st.trend_qty // old
                    st.last_trend_fill = state.seq
                else:  # probe sell
                    st.probe_qty -= q
                    if st.probe_qty <= 0:
                        st.probe_qty = 0
                        st.probe_entry = None
                        st.probe_peak = None

    def on_batch(self, state, batch):
        self._apply_fills(state, batch.get("fills", []))
        if state.warming_up:
            return []
        seq = state.seq
        orders = []
        spent = 0

        for sym in SYMBOLS:
            bar = state.latest.get(sym)
            if bar is None:
                continue
            px = int(bar["c"])
            st = self.sym[sym]
            st.closes.append(px)
            slow = st._sma(TREND_SLOW_WIN)
            st.slow_hist.append(slow if slow is not None else 0)

            # --- trend exit: trailing stop / stop-loss / max hold ---
            if st.trend_qty > 0:
                if st.peak == 0 or px > st.peak:
                    st.peak = px
                avg = st._avg_from_cost(state, sym)
                pnl_bp = None
                if avg is not None and avg > 0:
                    pnl_bp = px * BPS // avg - BPS
                held = seq - st.trend_opened
                if (pnl_bp is not None and (pnl_bp <= -TREND_STOP_BP or held >= TREND_HOLD_MAX)
                        or (st.peak > 0 and px * BPS // st.peak - BPS < -TRAIL_BP)):
                    orders.append({"side": "sell", "symbol": sym,
                                   "client_id": "trend-sell-%s-%d" % (sym, seq),
                                   "qty": st.trend_qty,
                                   "max_slippage_bps": MAX_SLIP})
                    continue
                # trend position open: may still add a rung on a deeper dip
                if (seq < NO_BUY_AFTER and st.trungs < TREND_RUNGS
                        and st._trend_up()):
                    zt = st._z(px, TREND_FAST_WIN)
                    if zt is not None and zt < -(TREND_DIP_BP + TREND_STEP_BP * st.trungs):
                        amt = min(TREND_RUNG, state.cash - spent)
                        if amt >= MIN_NOTIONAL:
                            self.n_buys += 1
                            orders.append({"side": "buy", "symbol": sym,
                                           "client_id": "trend%d" % self.n_buys,
                                           "notional_quote_units": amt,
                                           "max_slippage_bps": MAX_SLIP})
                            spent += amt
                    continue

            # --- probe exit: trailing stop / stop-loss / max hold ---
            if st.probe_qty > 0 and st.probe_entry is not None:
                if st.probe_peak is None or px > st.probe_peak:
                    st.probe_peak = px
                if (px <= st.probe_entry * (BPS - PROBE_STOP) // BPS
                        or px <= st.probe_peak * (BPS - PROBE_TRAIL) // BPS
                        or seq - st.probe_bar >= PROBE_HOLD):
                    orders.append({"side": "sell", "symbol": sym,
                                   "client_id": "probe-sell-%s-%d" % (sym, seq),
                                   "qty": st.probe_qty,
                                   "max_slippage_bps": MAX_SLIP})
                    continue

            # --- entries ---
            if seq >= NO_BUY_AFTER:
                continue
            if st.core_qty == 0:
                sig = False
                if len(st.closes) >= 6:
                    ret = (px - st.closes[-6]) * BPS // st.closes[-6]
                    if ret >= CORE_MOM:
                        sig = True
                if not sig and seq >= CORE_FALLBACK_BAR:
                    sig = True
                if sig:
                    amt = min(CORE_SIZE, state.cash - spent)
                    if amt >= MIN_NOTIONAL:
                        self.n_buys += 1
                        orders.append({"side": "buy", "symbol": sym,
                                       "client_id": "core%d" % self.n_buys,
                                       "notional_quote_units": amt,
                                       "max_slippage_bps": MAX_SLIP})
                        spent += amt
                        continue
            if st.trend_qty == 0 and st.probe_qty == 0:
                zt = st._z(px, TREND_FAST_WIN)
                if (seq >= st.cool_until and st._trend_up()
                        and zt is not None and zt < -TREND_DIP_BP):
                    amt = min(TREND_RUNG, state.cash - spent)
                    if amt >= MIN_NOTIONAL:
                        self.n_buys += 1
                        orders.append({"side": "buy", "symbol": sym,
                                       "client_id": "trend%d" % self.n_buys,
                                       "notional_quote_units": amt,
                                       "max_slippage_bps": MAX_SLIP})
                        spent += amt
                        continue
                if (st.probes < PROBE_MAX
                        and seq - st.last_trend_fill >= PROBE_IDLE and seq >= 5):
                    amt = min(PROBE_SIZE, state.cash - spent)
                    if amt >= MIN_NOTIONAL:
                        self.n_buys += 1
                        orders.append({"side": "buy", "symbol": sym,
                                       "client_id": "probe%d" % self.n_buys,
                                       "notional_quote_units": amt,
                                       "max_slippage_bps": MAX_SLIP})
                        spent += amt
        return orders


makefun_bars.run(Bot().on_batch)
