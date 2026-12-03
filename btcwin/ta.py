"""Technical-analysis feature library for the 15-minute BTC windows.  PAPER TRADING ONLY.

Everything here is a pure function of 1-minute candles that had CLOSED by the decision time t:
    bars = [(start_ts, o, h, l, c, v), ...] with start_ts + 60 <= t, oldest first.
`bars_upto(all_bars, t)` enforces that; nothing reads a later bar (unit-tested by appending poisoned future bars).

Indicators (1-min): RSI(14), MACD(12,26,9), EMA 9/21, SMA 20/50, Bollinger(20,2) + squeeze, rolling-60m VWAP,
ATR(14), Stochastic(14,3), rate of change, volume spike.
Structure (5-min bars built from the 1-min ones, pivots = 2-bar fractals, confirmed only once 2 later bars closed):
Fibonacci retracements of the last 2h swing, support/resistance (last pivot low/high), trend structure (HH/HL vs LH/LL),
rising/falling wedge, bull/bear flag, double top/bottom.
"""
import math

FIB_LEVELS = (0.382, 0.5, 0.618)

# one-liners shown in the app
SIGNAL_INFO = {
    "rsi_rev":      ("RSI reversal", "RSI(14) below 30 = oversold -> expect a bounce up; above 70 = overbought -> expect a dip."),
    "rsi_trend":    ("RSI trend", "RSI(14) above 60 = buyers in control -> up; below 40 -> down."),
    "macd_cross":   ("MACD cross", "MACD line just crossed its signal line (last 3 min): up-cross -> up, down-cross -> down."),
    "macd_trend":   ("MACD trend", "MACD histogram above zero -> up momentum; below -> down."),
    "ema_cross":    ("EMA 9/21", "Fast EMA(9) above slow EMA(21) -> uptrend; below -> downtrend."),
    "sma_cross":    ("SMA 20/50", "SMA(20) above SMA(50) -> uptrend (golden-cross style); below -> downtrend."),
    "bb_rev":       ("Bollinger reversal", "Close outside the 2-sigma Bollinger band -> expect a snap back inside."),
    "bb_squeeze":   ("Bollinger squeeze breakout", "Bands unusually narrow, then price closes outside one -> follow the breakout."),
    "vwap_trend":   ("VWAP", "Price above the rolling 60-min volume-weighted average -> up; below -> down."),
    "stoch_rev":    ("Stochastic", "%K under 20 crossing up through %D -> up; over 80 crossing down -> down."),
    "roc_mom":      ("Momentum / ROC", "Last 10 min moved more than ~1 ATR -> expect continuation."),
    "vol_spike":    ("Volume spike", "Last 3 min volume >= 3x normal -> follow the direction of that move."),
    "atr_breakout": ("ATR breakout", "5-min move bigger than 3x the average 1-min range -> continuation."),
    "fib_bounce":   ("Fibonacci bounce", "Price pulled back to the 38.2/50/61.8% level of the last 2h swing -> expect the swing to resume."),
    "sr_bounce":    ("Support/resistance bounce", "Price sitting just above the last swing low (support) -> up; just under the last swing high -> down."),
    "sr_break":     ("Support/resistance break", "Close above the last swing high -> breakout up; below the last swing low -> breakdown."),
    "structure":    ("Trend structure", "Higher highs + higher lows -> uptrend; lower highs + lower lows -> downtrend."),
    "wedge":        ("Wedge", "Falling wedge (lower highs/lows converging) is bullish; rising wedge is bearish."),
    "flag":         ("Bull/bear flag", "Sharp move (pole) then a tight drift the other way (flag) -> continuation of the pole."),
    "double":       ("Double bottom/top", "Two similar lows with a bounce between -> up; two similar highs -> down."),
}
SIGNALS = tuple(SIGNAL_INFO)

FEATURES = ("rsi", "macd_h", "ema_d", "sma_d", "bb_b", "bb_w", "vwap_d", "vol_regime", "stoch_k", "roc5", "roc15",
            "vol_ratio", "fib_pos", "fib_near", "sup_d", "res_d", "structure", "wedge", "flag", "double", "sr_break")


# --------------------------------------------------------------------------- basics

def bars_upto(all_bars, t):
    """Only candles that had closed by time t."""
    return [b for b in all_bars if b[0] + 60 <= t]


def ema_series(xs, n):
    if not xs:
        return []
    k = 2.0 / (n + 1)
    out = [xs[0]]
    for x in xs[1:]:
        out.append(out[-1] + k * (x - out[-1]))
    return out


def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    gains = losses = 0.0
    for a, b in zip(closes[:n], closes[1:n + 1]):
        d = b - a
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for a, b in zip(closes[n:-1], closes[n + 1:]):
        d = b - a
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def macd(closes, fast=12, slow=26, sig=9):
    """-> list of (macd, signal, hist) for every bar (needs >= slow+sig bars to be meaningful)."""
    if len(closes) < slow + sig:
        return []
    ef, es = ema_series(closes, fast), ema_series(closes, slow)
    m = [a - b for a, b in zip(ef, es)]
    s = ema_series(m, sig)
    return [(a, b, a - b) for a, b in zip(m, s)]


def bollinger(closes, n=20, k=2.0):
    if len(closes) < n:
        return None
    w = closes[-n:]
    mu = sum(w) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in w) / n)
    return mu, mu + k * sd, mu - k * sd, sd


def atr(bars, n=14):
    if len(bars) < n + 1:
        return None
    trs = []
    for prev, b in zip(bars[-n - 1:-1], bars[-n:]):
        trs.append(max(b[2] - b[3], abs(b[2] - prev[4]), abs(b[3] - prev[4])))
    return sum(trs) / n


def stochastic(bars, n=14, d=3):
    """-> (%K list for the last d bars, %D)"""
    if len(bars) < n + d - 1:
        return None, None
    ks = []
    for j in range(d):
        end = len(bars) - (d - 1 - j)
        w = bars[end - n:end]
        hi, lo = max(b[2] for b in w), min(b[3] for b in w)
        ks.append(50.0 if hi == lo else 100.0 * (w[-1][4] - lo) / (hi - lo))
    return ks, sum(ks) / d


def vwap(bars, n=60):
    w = bars[-n:]
    vol = sum(b[5] for b in w)
    if vol <= 0:
        return None
    return sum((b[2] + b[3] + b[4]) / 3.0 * b[5] for b in w) / vol


# --------------------------------------------------------------------------- 5-min bars + pivots

def resample(bars, t, minutes=5, count=48):
    """5-min OHLCV bars ending exactly at t (bucket j = [t-(j+1)*5m, t-j*5m)), oldest first; empty buckets skipped."""
    span = minutes * 60
    buckets = {}
    lo_ts = t - span * count
    for b in bars:
        if b[0] < lo_ts or b[0] + 60 > t:
            continue
        j = (t - b[0] - 60) // span            # 0 = most recent bucket
        buckets.setdefault(j, []).append(b)
    out = []
    for j in sorted(buckets, reverse=True):
        bs = sorted(buckets[j])
        out.append((t - (j + 1) * span, bs[0][1], max(x[2] for x in bs), min(x[3] for x in bs), bs[-1][4], sum(x[5] for x in bs)))
    return out


def pivots(bars, k=2):
    """Fractal pivots: (index, price) highs and lows. A pivot at i needs k CLOSED bars on both sides, so the
    last k bars can never be pivots (that is what keeps this free of look-ahead)."""
    highs, lows = [], []
    for i in range(k, len(bars) - k):
        h, l = bars[i][2], bars[i][3]
        if all(h > bars[j][2] for j in range(i - k, i)) and all(h >= bars[j][2] for j in range(i + 1, i + k + 1)):
            highs.append((i, h))
        if all(l < bars[j][3] for j in range(i - k, i)) and all(l <= bars[j][3] for j in range(i + 1, i + k + 1)):
            lows.append((i, l))
    return highs, lows


def _slope(pts):
    n = len(pts)
    if n < 2:
        return None
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    den = sum((p[0] - mx) ** 2 for p in pts)
    return sum((p[0] - mx) * (p[1] - my) for p in pts) / den if den else None


# --------------------------------------------------------------------------- pattern detectors (5-min bars)

def detect_structure(highs, lows):
    """+1 higher highs AND higher lows, -1 lower highs AND lower lows, else 0 (uses the last two pivots of each)."""
    if len(highs) < 2 or len(lows) < 2:
        return 0
    hh, hl = highs[-1][1] > highs[-2][1], lows[-1][1] > lows[-2][1]
    lh, ll = highs[-1][1] < highs[-2][1], lows[-1][1] < lows[-2][1]
    return 1 if (hh and hl) else (-1 if (lh and ll) else 0)


def detect_wedge(highs, lows, n=3):
    """Falling wedge (+1): highs and lows both slope down and converge (highs fall faster).
    Rising wedge (-1): both slope up and converge (lows rise faster)."""
    hs, ls = highs[-n:], lows[-n:]
    if len(hs) < 2 or len(ls) < 2:
        return 0
    sh, sl = _slope(hs), _slope(ls)
    if sh is None or sl is None:
        return 0
    if sh < 0 and sl < 0 and sh < sl:
        return 1
    if sh > 0 and sl > 0 and sl > sh:
        return -1
    return 0


def detect_flag(b5, atr5, pole_bars=6, flag_bars=4):
    """Bull flag (+1): pole up >= 3*ATR over `pole_bars`, then `flag_bars` with a small range (<= half the pole)
    drifting flat/down while holding the upper half of the pole. Bear flag (-1) mirrored."""
    if atr5 is None or atr5 <= 0 or len(b5) < pole_bars + flag_bars + 1:
        return 0
    pole = b5[-(pole_bars + flag_bars + 1):-flag_bars]
    flag = b5[-flag_bars:]
    move = pole[-1][4] - pole[0][1]
    frange = max(b[2] for b in flag) - min(b[3] for b in flag)
    drift = flag[-1][4] - flag[0][1]
    if abs(move) < 3 * atr5 or frange > 0.5 * abs(move):
        return 0
    mid = (pole[0][1] + pole[-1][4]) / 2
    if move > 0 and drift <= 0.1 * abs(move) and flag[-1][4] > mid:
        return 1
    if move < 0 and drift >= -0.1 * abs(move) and flag[-1][4] < mid:
        return -1
    return 0


def detect_double(highs, lows, close, atr5, tol=0.6):
    """Double bottom (+1): the last two pivot lows within tol*ATR of each other, a pivot high between them at least
    1 ATR higher, and price back above the lows. Double top (-1) mirrored. The most recent completed pattern wins."""
    if atr5 is None or atr5 <= 0:
        return 0
    res, when = 0, -1
    if len(lows) >= 2:
        (i1, l1), (i2, l2) = lows[-2], lows[-1]
        mids = [h for (i, h) in highs if i1 < i < i2]
        if abs(l1 - l2) <= tol * atr5 and mids and max(mids) - max(l1, l2) >= atr5 and close > max(l1, l2):
            res, when = 1, i2
    if len(highs) >= 2:
        (i1, h1), (i2, h2) = highs[-2], highs[-1]
        mids = [l for (i, l) in lows if i1 < i < i2]
        if abs(h1 - h2) <= tol * atr5 and mids and min(h1, h2) - min(mids) >= atr5 and close < min(h1, h2) and i2 > when:
            res, when = -1, i2
    return res


def fib_context(b5, close, atr5, lookback=24):
    """Swing high/low over the last `lookback` 5-min bars (2h). Returns (signal, position 0..1, distance to the
    nearest fib level in units of the swing range). Up-leg (low before high): pullback to a level -> +1."""
    w = b5[-lookback:]
    if len(w) < 6 or atr5 is None:
        return 0, 0.5, 1.0
    ih = max(range(len(w)), key=lambda i: w[i][2])
    il = min(range(len(w)), key=lambda i: w[i][3])
    H, L = w[ih][2], w[il][3]
    rng = H - L
    if rng <= 0:
        return 0, 0.5, 1.0
    pos = (close - L) / rng
    if il < ih:                                    # up-leg: retracement levels measured down from the high
        levels = [H - r * rng for r in FIB_LEVELS]
    else:                                          # down-leg: measured up from the low
        levels = [L + r * rng for r in FIB_LEVELS]
    near = min(abs(close - lv) for lv in levels) / rng
    sig = 0
    if rng >= 2 * atr5 and near <= 0.06 and L < close < H:
        sig = 1 if il < ih else -1
    return sig, pos, near


# --------------------------------------------------------------------------- features + signals

def features(bars, t):
    """-> (features dict, signals dict) using only candles closed by t. None if there is not enough history."""
    bars = bars_upto(bars, t)
    if len(bars) < 120:
        return None, None
    bars = bars[-240:]
    closes = [b[4] for b in bars]
    c = closes[-1]
    a1 = atr(bars, 14)
    if not a1 or a1 <= 0:
        return None, None
    f, s = {}, {}
    # RSI
    r = rsi(closes, 14)
    f["rsi"] = (r - 50) / 50
    s["rsi_rev"] = 1 if r < 30 else (-1 if r > 70 else 0)
    s["rsi_trend"] = 1 if r > 60 else (-1 if r < 40 else 0)
    # MACD
    md = macd(closes)
    h_now = md[-1][2]
    f["macd_h"] = h_now / a1
    s["macd_trend"] = 1 if h_now > 0 else (-1 if h_now < 0 else 0)
    cross = 0
    for j in range(1, 4):                          # crossed within the last 3 bars?
        a, b = md[-j - 1][2], md[-j][2]
        if a <= 0 < b:
            cross = 1
            break
        if a >= 0 > b:
            cross = -1
            break
    s["macd_cross"] = cross
    # moving averages
    e9, e21 = ema_series(closes, 9)[-1], ema_series(closes, 21)[-1]
    f["ema_d"] = (e9 - e21) / a1
    s["ema_cross"] = 1 if e9 > e21 else -1
    s20, s50 = sma(closes, 20), sma(closes, 50)
    f["sma_d"] = (s20 - s50) / a1
    s["sma_cross"] = 1 if s20 > s50 else -1
    # Bollinger + squeeze (width percentile over the last 100 bars)
    mu, up, lo, sd = bollinger(closes)
    f["bb_b"] = ((c - lo) / (up - lo) - 0.5) if up > lo else 0.0
    widths = []
    for k in range(100):
        sub = closes[: len(closes) - k]
        if len(sub) < 20:
            break
        widths.append(bollinger(sub)[3])
    wpct = sum(1 for w in widths if w < sd) / len(widths)
    f["bb_w"] = wpct - 0.5
    s["bb_rev"] = 1 if c < lo else (-1 if c > up else 0)
    prev = widths[1] if len(widths) > 1 else sd       # width one bar ago, before the (possible) breakout bar
    squeezed = len(widths) >= 50 and sum(1 for w in widths if w < prev) / len(widths) <= 0.2
    s["bb_squeeze"] = (1 if c > up else (-1 if c < lo else 0)) if squeezed else 0
    # VWAP
    vw = vwap(bars, 60)
    f["vwap_d"] = (c - vw) / a1 if vw else 0.0
    s["vwap_trend"] = (1 if c > vw else -1) if vw else 0
    # volatility regime
    f["vol_regime"] = a1 / c * 1e4
    # Stochastic
    ks, dv = stochastic(bars)
    f["stoch_k"] = (ks[-1] - 50) / 50
    st = 0
    if ks[-2] <= dv <= ks[-1] and min(ks) < 20:
        st = 1
    elif ks[-2] >= dv >= ks[-1] and max(ks) > 80:
        st = -1
    s["stoch_rev"] = st
    # momentum / ROC
    f["roc5"] = (c - closes[-6]) / a1
    f["roc15"] = (c - closes[-16]) / a1
    m10 = c - closes[-11]
    s["roc_mom"] = 1 if m10 > 1.0 * a1 * math.sqrt(10) else (-1 if m10 < -1.0 * a1 * math.sqrt(10) else 0)
    # volume spike
    vols = sorted(b[5] for b in bars[-63:-3])
    med = vols[len(vols) // 2] if vols else 0
    v3 = sum(b[5] for b in bars[-3:]) / 3
    vr = v3 / med if med > 0 else 1.0
    f["vol_ratio"] = math.log(max(vr, 1e-3))
    mv3 = c - closes[-4]
    s["vol_spike"] = (1 if mv3 > 0 else (-1 if mv3 < 0 else 0)) if vr >= 3 else 0
    m5 = c - closes[-6]
    s["atr_breakout"] = 1 if m5 > 3 * a1 else (-1 if m5 < -3 * a1 else 0)
    # 5-minute structure
    b5 = resample(bars, t, 5, 48)
    a5 = atr(b5, 14) if len(b5) >= 15 else None
    highs, lows = pivots(b5, 2)
    fs, fpos, fnear = fib_context(b5, c, a5)
    s["fib_bounce"] = fs
    f["fib_pos"] = fpos - 0.5
    f["fib_near"] = fnear
    sup = lows[-1][1] if lows else None
    res = highs[-1][1] if highs else None
    a5x = a5 or a1 * math.sqrt(5)
    f["sup_d"] = max(-5.0, min(5.0, (c - sup) / a5x)) if sup else 5.0
    f["res_d"] = max(-5.0, min(5.0, (res - c) / a5x)) if res else 5.0
    sb = 0
    if sup is not None and 0 <= c - sup <= 0.3 * a5x:
        sb = 1
    elif res is not None and 0 <= res - c <= 0.3 * a5x:
        sb = -1
    s["sr_bounce"] = sb
    brk = 0
    if res is not None and c > res:
        brk = 1
    elif sup is not None and c < sup:
        brk = -1
    s["sr_break"] = brk
    f["sr_break"] = brk
    s["structure"] = f["structure"] = detect_structure(highs, lows)
    s["wedge"] = f["wedge"] = detect_wedge(highs, lows)
    s["flag"] = f["flag"] = detect_flag(b5, a5)
    s["double"] = f["double"] = detect_double(highs, lows, c, a5)
    for k in f:
        f[k] = max(-5.0, min(5.0, float(f[k])))
    return f, s
