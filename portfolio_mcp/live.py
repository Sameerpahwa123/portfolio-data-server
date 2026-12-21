"""Live prices for IBKR holdings, including pre-market and after-hours.

IBKR Flex statements are end-of-day only, so share counts and cash come from the latest statement while
each holding is re-priced at its latest trade from Yahoo Finance (1-minute bars with prepost=True). Prices are
cached in live_prices.json; dashboard and pie read that file via overlay_metrics() / live_price().
"""

import json
import warnings
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
LIVE_FILE = ROOT / "live_prices.json"
NY = ZoneInfo("America/New_York")
MAX_AGE_H = 96  # ignore cached prices older than this (stale file after a long break)


def session_of(ts: datetime) -> str:
    t = ts.astimezone(NY)
    if t.weekday() >= 5:
        return "weekend (last trade)"
    hm = t.hour * 60 + t.minute
    if 4 * 60 <= hm < 9 * 60 + 30:
        return "pre-market"
    if 9 * 60 + 30 <= hm < 16 * 60:
        return "market"
    if 16 * 60 <= hm < 20 * 60:
        return "after-hours"
    return "overnight (last trade)"


def fetch(symbols: list[str]) -> dict[str, dict]:
    """Latest trade per symbol, extended hours included. Writes live_prices.json; returns what it wrote."""
    import yfinance as yf
    warnings.filterwarnings("ignore")
    out = {}
    for s in sorted(set(symbols)):
        try:
            h = yf.Ticker(s).history(period="5d", interval="1m", prepost=True)
            if h.empty:
                continue
            ts = h.index[-1].to_pydatetime()
            out[s] = {"price": round(float(h["Close"].iloc[-1]), 4), "time": ts.isoformat(), "session": session_of(ts)}
        except Exception as e:  # one bad symbol must not stop the others
            print(f"live price {s}: {type(e).__name__}: {e}")
    data = {"fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"), "prices": out}
    LIVE_FILE.write_text(json.dumps(data, indent=2) + "\n")
    return out


def load() -> dict[str, dict]:
    try:
        data = json.loads(LIVE_FILE.read_text())
        age = datetime.now(timezone.utc) - datetime.fromisoformat(data["fetched"])
        return data["prices"] if age.total_seconds() < MAX_AGE_H * 3600 else {}
    except (OSError, ValueError, KeyError):
        return {}


def live_price(symbol: str, prices: dict | None = None) -> float | None:
    p = (load() if prices is None else prices).get(symbol)
    return p["price"] if p else None


def stamp(prices: dict | None = None) -> str:
    """'GLD 332.96 pre-market 08:33 ET · ...' for page footers; '' when there are no live prices."""
    prices = load() if prices is None else prices
    return " · ".join(f"{s} {p['price']:,.2f} {p['session']} {datetime.fromisoformat(p['time']).astimezone(NY):%H:%M} ET"
                      for s, p in sorted(prices.items()))


def overlay_metrics(m, prices: dict) -> None:
    """Re-price an IBKR account's positions at live prices (USD stocks/ETFs only). Value and unrealized move
    by the same amount, so the reconciliation residual is unchanged; checks keep IBKR's statement figures."""
    delta_total = 0.0
    for p in m.positions:
        lp = prices.get(p["symbol"])
        if not lp or p.get("currency") not in (None, "USD") or p.get("asset_category") not in ("STK", "ETF", None):
            continue
        new_value = round((p["qty"] or 0) * lp["price"], 2)
        d = new_value - p["value"]
        delta_total += d
        p.update(mark=lp["price"], value=new_value, unrealized=round(p["unrealized"] + d, 2), live=lp["session"])
        p["unrealized_pct"] = round(p["unrealized"] / abs(p["cost"]) * 100, 2) if p["cost"] else None
    if not delta_total:
        return
    m.unrealized += delta_total
    m.current_value += delta_total
    m.net_pnl += delta_total
    for p in m.positions:
        p["share_of_unrealized"] = round(p["unrealized"] / m.unrealized * 100, 1) if m.unrealized else None
    m.positions.sort(key=lambda p: -abs(p["unrealized"]))
