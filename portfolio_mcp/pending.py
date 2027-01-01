"""Trades typed into pending_trades.json until IBKR's end-of-day statement includes them.

An entry counts only while the account's latest statement ends before its trade_date. From that statement on,
IBKR's own rows are used and the entry is ignored, so a trade is never counted twice. The database is not touched.
Buys only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load(path: Path, label: str, history_to: str | None) -> list[dict[str, Any]]:
    """One row per symbol for this account: qty, cost (incl. commission), commission, last fill price."""
    if not path.exists():
        return []
    out: dict[str, dict[str, Any]] = {}
    for t in json.loads(path.read_text())["trades"]:
        if t["side"] != "BUY":
            raise ValueError(f"pending_trades.json: only BUY is supported, got {t['side']!r}")
        if t["account"] != label or (history_to or "") >= t["trade_date"]:
            continue
        p = out.setdefault(t["symbol"], {"symbol": t["symbol"], "qty": 0.0, "cost": 0.0, "commission": 0.0})
        p["qty"] += t["qty"]
        p["cost"] += t["qty"] * t["price"] + t["commission"]
        p["commission"] += t["commission"]
        p["price"], p["trade_date"] = t["price"], t["trade_date"]
    return list(out.values())


def overlay_metrics(m: Any, pending: list[dict[str, Any]]) -> None:
    """Add pending buys to an account. Cash turns into shares, so the account value moves only by the commission
    and any price change since the fill; the reconciliation checks keep IBKR's statement figures."""
    for t in pending:
        p = next((x for x in m.positions if x["symbol"] == t["symbol"]), None)
        if p is None:
            p = {"symbol": t["symbol"], "asset_category": "STK", "currency": "USD", "qty": 0.0, "avg_cost": None,
                 "mark": t["price"], "cost": 0.0, "value": 0.0, "unrealized": 0.0}
            m.positions.append(p)
        value = t["qty"] * p["mark"]
        d = value - t["cost"]
        p["qty"] += t["qty"]
        p["cost"] = round(p["cost"] + t["cost"], 2)
        p["value"] = round(p["value"] + value, 2)
        p["unrealized"] = round(p["unrealized"] + d, 2)
        p["avg_cost"] = p["cost"] / p["qty"]
        p["unrealized_pct"] = round(p["unrealized"] / abs(p["cost"]) * 100, 2)
        p["pending"] = t["qty"]
        m.unrealized += d
        m.current_value += d
        m.net_pnl += d
        m.fees_paid += t["commission"]
    if pending:
        for p in m.positions:
            p["share_of_unrealized"] = round(p["unrealized"] / m.unrealized * 100, 1) if m.unrealized else None
        m.positions.sort(key=lambda p: -abs(p["unrealized"]))
