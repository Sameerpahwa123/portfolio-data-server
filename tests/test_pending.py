import json

from portfolio_mcp import pending
from portfolio_mcp.metrics import AccountMetrics

T = {"account": "options", "trade_date": "2026-12-29", "symbol": "BIL", "side": "BUY", "qty": 10, "price": 91.0,
     "commission": 1.0}


def write(tmp_path):
    f = tmp_path / "pending_trades.json"
    f.write_text(json.dumps({"trades": [T, {**T, "qty": 1, "commission": 0.5}]}))
    return f


def test_counts_only_until_the_statement_covers_the_trade(tmp_path):
    f = write(tmp_path)
    (p,) = pending.load(f, "options", "2026-12-28")
    assert (p["qty"], p["cost"], p["commission"]) == (11, 1002.5, 1.5)
    assert pending.load(f, "options", "2026-12-29") == []
    assert pending.load(f, "options", "2026-12-30") == []
    assert pending.load(f, "gold", "2026-12-28") == []
    assert pending.load(tmp_path / "none.json", "options", "2026-12-28") == []


def test_overlay_moves_value_only_by_commission(tmp_path):
    m = AccountMetrics("options", "U1", current_value=2000.0)
    pending.overlay_metrics(m, pending.load(write(tmp_path), "options", "2026-12-28"))
    assert round(m.current_value, 2) == 1998.5 and round(m.unrealized, 2) == -1.5 and m.fees_paid == 1.5
    assert m.positions[0]["qty"] == 11 and m.positions[0]["value"] == 1001.0
