"""Allocation page -> ./pie.html (self-contained, no CDN). Two pies, same entities and colors:

  1. Current value: each position at market value, all IBKR cash as one "Cash" slice, manual accounts.
  2. Money put in:  each position at cost basis (what you paid for the shares still held, incl. commissions),
                    cash and manual accounts unchanged.

    .venv/bin/python pie.py [--no-open]
"""

import html
import json
import math
import subprocess
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from portfolio_mcp import countdown  # noqa: E402
from portfolio_mcp import analytics as an  # noqa: E402
from portfolio_mcp import live  # noqa: E402
from portfolio_mcp.config import load_config  # noqa: E402
from portfolio_mcp.service import PortfolioService  # noqa: E402

OUT = Path(__file__).resolve().parent / "pie.html"
SLOTS = 8  # categorical slots defined in CSS (fixed order, never cycled)
# Cash earmarked for buying dips: each entry becomes its own slice and is taken out of Cash, in this order.
POD1 = "Pod 1 → Buy the Dipper"  # group label for every dip-pod slice (dip buys, tactical cash, resting orders)
SHORT = {"Tactical buy-the-dip cash": "Tactical cash · S&P 500",
         "Tactical buy-the-dip cash (Nasdaq)": "Tactical cash · Nasdaq 100"}
TACTICAL_CASH: dict[str, float] = {}  # dip buying retired 2026-12-24: all cash is one pile
# Strategy sleeves (qqq_sleeve.json): the sleeve's positions and its uninvested cash are shown together as one group.
SLEEVE_FILE = Path(__file__).resolve().parent / "qqq_sleeve.json"


def load_sleeve() -> dict | None:
    return json.loads(SLEEVE_FILE.read_text()) if SLEEVE_FILE.exists() else None


# Crypto sleeve (crypto_sleeve.json): one slice per coin = its unused allocation + its open manual position.
CRYPTO_FILE = Path(__file__).resolve().parent / "crypto_sleeve.json"


def load_crypto() -> dict | None:
    return json.loads(CRYPTO_FILE.read_text()) if CRYPTO_FILE.exists() else None


def entities(svc: PortfolioService) -> tuple[list[dict], str]:
    """One entry per slice, in a fixed order (positions by value, Cash, manual accounts) so color follows entity."""
    positions: dict[str, dict] = {}
    cash = 0.0
    prices = live.load()  # live prices incl. pre/after-hours, if fresh
    with closing(svc.db.connect()) as conn:
        accts = svc._accounts(conn, "all")
        as_of = max(a.history_to or "" for a in accts)
        for a, r in an.latest_positions(conn, accts):
            fx = an._fx(r)
            p = positions.setdefault(r["symbol"], {"name": r["symbol"], "kind": r["asset_category"], "value": 0.0,
                                                   "invested": 0.0, "qty": 0.0, "accounts": set()})
            lp = live.live_price(r["symbol"], prices) if r["currency"] in (None, "USD") else None
            p["value"] += (r["position"] or 0) * lp if lp is not None else (r["position_value"] or 0) * fx
            p["invested"] += (r["cost_basis_money"] or 0) * fx
            p["qty"] += r["position"] or 0
            p["accounts"].add(a.label)
        for a in accts:
            row = conn.execute("SELECT cash FROM nav WHERE account_id=? AND report_date=?",
                               (a.account_id, a.history_to)).fetchone()
            cash += (row["cash"] or 0) if row else 0
            for t in svc.pending(a.label, a.history_to):  # typed-in buys the statement does not cover yet
                p = positions.setdefault(t["symbol"], {"name": t["symbol"], "kind": "STK", "value": 0.0,
                                                       "invested": 0.0, "qty": 0.0, "accounts": set()})
                lp = live.live_price(t["symbol"], prices)
                p["value"] += t["qty"] * (lp if lp is not None else t["price"])
                p["invested"] += t["cost"]
                p["qty"] += t["qty"]
                p["accounts"].add(a.label)
                p["pending"] = p.get("pending", 0.0) + t["qty"]
                cash -= t["cost"]
    out = sorted(positions.values(), key=lambda p: -abs(p["value"]))
    sleeve = load_sleeve()
    sleeve_pos = [p for p in out if sleeve and p["name"] in sleeve.get("symbols", [])]
    out = [p for p in out if p not in sleeve_pos]
    for p in out:
        pnl = p["value"] - p["invested"]
        p["account"] = ", ".join(sorted(p.pop("accounts")))
        p["detail"] = f"{p.pop('qty'):g} shares · unrealized {'+' if pnl >= 0 else '-'}${abs(pnl):,.2f}"
        if p.get("pending"):
            p["detail"] += f" · {p['pending']:g} typed in until IBKR's statement arrives"
    # Manual accounts (Capital.com) hold only cash right now, so they are part of the Cash slice.
    manual = svc.config.manual
    ibkr_cash = cash
    cash += sum(m.current_value for m in manual)
    spent: dict[str, float] = {}  # tactical bucket -> cost of manual positions it paid for
    pod1: list[dict] = []  # Pod 1 slices, appended after Cash so the group sits together
    crypto = load_crypto()
    coin_syms = {c["symbol"] for c in crypto["coins"].values()} if crypto else set()
    held: dict[str, list] = {}  # crypto symbol -> [cost, current value]
    for m in manual:
        for mp in m.positions:
            cash -= mp.cost
            if mp.symbol in coin_syms:  # shown inside its coin's slice, not on its own
                h = held.setdefault(mp.symbol, [0.0, 0.0])
                h[0], h[1] = h[0] + mp.cost, h[1] + mp.value
                continue
            spent[mp.pod] = spent.get(mp.pod, 0.0) + mp.cost
            (pod1 if mp.pod else out).append({"name": f"{mp.symbol} ({'dip buys' if mp.pod else m.label})", "kind": "MANUAL_POS",
                        "group": POD1 if mp.pod else None,
                        "value": mp.value, "invested": mp.cost, "account": m.label,
                        "detail": f"{mp.name} · {mp.qty:g} @ {mp.price:,.2f} · opened {mp.opened} · "
                        + (f"now {mp.mark:,.2f} ({mp.mark_as_of}), {'+' if mp.pnl >= 0 else '-'}${abs(mp.pnl):,.2f}"
                           if mp.mark is not None else "manual entry at entry price")})
    labels = [a.label for a in sorted(accts, key=lambda a: a.label)] + [m.label for m in manual]
    detail = f"IBKR ${ibkr_cash:,.2f}" + "".join(
        f" + {'Capital.com' if m.label == 'capital.com' else m.title} ${m.current_value:,.2f} (manual, {m.as_of})"
        for m in manual)
    buckets, left = [], max(cash, 0.0)
    for name, amount in TACTICAL_CASH.items():  # never earmark more cash than exists
        take = min(max(amount - spent.get(name, 0.0), 0.0), left)  # what the pod has not spent yet
        left -= take
        if take > 0:
            buckets.append((name, take))
    # Resting dip limit orders (dipper_pods.json): cash committed to an order, shown as its own slice and taken
    # out of the pod's tactical bucket.
    resting, rest_lines = 0.0, []
    pods_file = Path(__file__).resolve().parent / "dipper_pods.json"
    if pods_file.exists():
        for pod in json.loads(pods_file.read_text()).get("pods", []):
            amt = sum(o["usd"] for o in pod.get("resting", []))
            for i, (bname, bval) in enumerate(buckets):
                if bname == pod.get("bucket"):
                    take = min(amt, bval)
                    buckets[i] = (bname, bval - take)
                    resting += take
            rest_lines += [f"{o['symbol']} L{o['level']} ${o['usd']:,.2f} @ {o['price']:,.2f}" for o in pod.get("resting", [])]
    rest = cash - sum(v for _, v in buckets) - resting
    pos_cost = sum(spent.values())
    out.append({"name": "Cash", "kind": "CASH", "value": rest, "invested": rest, "account": ", ".join(labels),
                "detail": detail + (f" − ${pos_cost:,.2f} in manual positions" if pos_cost else "")
                + (f" − ${sum(v for _, v in buckets) + resting:,.2f} set aside for buying dips" if buckets or resting else ""),
                "manual": [(m.label, m.as_of) for m in manual]})
    out += pod1
    if sleeve:  # sleeve group: its positions (already in the IBKR data) + its cash, carved out of the Cash slice
        group = sleeve["name"]
        spent_sleeve = sum(p["invested"] for p in sleeve_pos)
        cash_slice = next(p for p in out if p["name"] == "Cash")
        # the sleeve lives at IBKR, so it can only claim IBKR cash, never Capital.com's
        need = max(sleeve["start"] - spent_sleeve, 0.0)
        parked = []
        for p in [p for p in out if p["name"] in sleeve.get("parked_in", []) and p["invested"] > 0]:
            f = min(need / p["invested"], 1.0)  # share of this T-bill ETF that is parked sleeve money, at cost
            if f <= 0:
                continue
            need -= p["invested"] * f
            parked.append({**p, "name": f"{p['name']} · parked for QQQ", "group": group, "value": p["value"] * f,
                           "invested": p["invested"] * f, "detail": f"{f * 100:.0f}% of the {p['name']} held · {p['detail']}"})
            p["value"], p["invested"] = p["value"] * (1 - f), p["invested"] * (1 - f)
            p["detail"] = f"the {100 - f * 100:.0f}% not parked for QQQ · {p['detail']}"
            if p["invested"] < 0.005:
                out.remove(p)
        s_cash = min(need, max(cash_slice["value"], 0.0), max(ibkr_cash, 0.0))
        cash_slice["value"] -= s_cash
        cash_slice["invested"] -= s_cash
        cash_slice["detail"] += f" − ${s_cash:,.2f} sleeve cash ({group})"
        for p in sleeve_pos:
            p["group"] = group
            out.append(p)
        out += parked
        if s_cash >= 0.005 or not parked:
            out.append({"name": "Sleeve cash · QQQ tiered", "kind": "CASH", "value": s_cash, "invested": s_cash,
                        "group": group, "account": "earmarked from cash",
                        "detail": f"uninvested sleeve money, plain cash (started ${sleeve['start']:,.0f} on {sleeve['started']})"})
    if crypto:  # one slice per coin, its unused money carved out of the Cash slice
        cash_slice = next(p for p in out if p["name"] == "Cash")
        for coin, c in crypto["coins"].items():
            cost, val = held.get(c["symbol"], [0.0, 0.0])
            free = min(max(c["start"] - cost, 0.0), max(cash_slice["value"], 0.0))
            cash_slice["value"] -= free
            cash_slice["invested"] -= free
            cash_slice["detail"] += f" − ${free:,.2f} {coin} money ({crypto['name']})"
            out.append({"name": f"{coin} · ${c['start']:,.0f} allocated", "kind": "CASH", "value": free + val,
                        "invested": free + cost, "group": crypto["name"], "account": crypto["account"],
                        "detail": f"in {coin} ${val:,.2f} · waiting in cash ${free:,.2f}"})
    for name, take in buckets:
        out.append({"name": SHORT.get(name, name), "kind": "CASH", "value": take, "invested": take, "group": POD1,
                    "account": "earmarked from cash", "detail": f"${take:,.2f} kept aside to buy dips"})
    if resting > 0:
        out.append({"name": "Resting limit orders", "kind": "CASH", "value": resting, "invested": resting,
                    "group": POD1, "account": "capital.com", "detail": "; ".join(rest_lines)})
    if len(out) > SLOTS:  # fold the tail rather than inventing a 9th hue
        tail = out[SLOTS - 1:]
        out = out[:SLOTS - 1] + [{"name": "Other", "kind": "MIXED", "account": "",
                                  "value": sum(t["value"] for t in tail), "invested": sum(t["invested"] for t in tail),
                                  "detail": f"{len(tail)} holdings"}]
    return out, as_of


def pie_svg(parts: list[dict], key: str, label: str) -> str:
    e = html.escape
    total = sum(p[key] for p in parts)
    cx, cy, r = 260, 220, 150
    ang = -math.pi / 2
    paths, labels, grp = [], [], {}
    for i, p in enumerate(parts):
        v = p[key]
        if v <= 0:
            continue
        share = v / total
        a0, a1 = ang, ang + share * 2 * math.pi
        ang = a1
        x0, y0, x1, y1 = cx + r * math.cos(a0), cy + r * math.sin(a0), cx + r * math.cos(a1), cy + r * math.sin(a1)
        mid = (a0 + a1) / 2
        if p.get("group"):
            g = grp.setdefault(p["group"], [a0, a1, 0.0])
            g[1], g[2] = a1, g[2] + v
        slot = f"var(--series-{i + 1})"
        extra = ""
        if p["kind"] not in ("CASH", "MANUAL", "MANUAL_POS"):
            extra = (f" · invested ${p['invested']:,.2f}" if key == "value" else f" · now worth ${p['value']:,.2f}")
        tip = json.dumps({"name": (f"{p['group']} · " if p.get("group") else "") + p["name"], "value": f"${v:,.2f}", "share": f"{share * 100:.1f}%",
                          "detail": f"{p['account']} · {p['detail']}{extra}", "what": label})
        if share > 0.9999:  # a single slice is a full circle
            shape = f'<circle cx="{cx}" cy="{cy}" r="{r}"'
        else:
            shape = (f'<path d="M{cx},{cy} L{x0:.2f},{y0:.2f} A{r},{r} 0 {1 if a1 - a0 > math.pi else 0} 1 '
                     f'{x1:.2f},{y1:.2f} Z"')
        paths.append(f'{shape} class="slice" fill="{slot}" tabindex="0" role="img" '
                     f'aria-label="{e(p["name"])}: ${v:,.2f}, {share * 100:.1f}%" data-tip=\'{e(tip)}\'/>')
        labels.append({"mid": mid, "right": math.cos(mid) >= 0, "y": cy + (r + 32) * math.sin(mid),
                       "name": p["name"], "val": f"{share * 100:.1f}% · ${v:,.0f}"})
    # Keep labels on each side at least GAP apart (small neighbouring slices otherwise collide), then place
    # each one just outside the circle at its new height, with a leader from its slice.
    gap, lr, out = 38, r + 32, []
    for right in (True, False):
        side = sorted((lb for lb in labels if lb["right"] == right), key=lambda lb: lb["y"])
        for a, b in zip(side, side[1:]):
            b["y"] = max(b["y"], a["y"] + gap)
        overflow = (side[-1]["y"] - (cy + lr)) if side else 0
        if overflow > 0:  # pushed past the bottom: shift the stack back up
            for lb in side:
                lb["y"] -= overflow
            for a, b in zip(reversed(side[1:]), reversed(side[:-1])):
                b["y"] = min(b["y"], a["y"] - gap)
        for lb in side:
            dy = lb["y"] - cy
            dx = math.sqrt(max(lr * lr - dy * dy, 0.0))
            lx = cx + dx if right else cx - dx
            sx, sy = cx + (r + 6) * math.cos(lb["mid"]), cy + (r + 6) * math.sin(lb["mid"])
            anchor = "start" if right else "end"
            out.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{lx + (-4 if right else 4):.1f}" y2="{lb["y"]:.1f}" class="leader"/>'
                       f'<text x="{lx:.1f}" y="{lb["y"] - 6:.1f}" text-anchor="{anchor}" class="lab">{e(lb["name"])}</text>'
                       f'<text x="{lx:.1f}" y="{lb["y"] + 12:.1f}" text-anchor="{anchor}" class="val">{lb["val"]}</text>')
    for name, (a0, a1, v) in grp.items():  # thick band just outside the group's slices, labelled inside the pie
        br = r + 12
        if len(grp) > 1:  # keep neighbouring group bands visibly apart
            a0, a1 = a0 + 0.02, a1 - 0.02
        x0, y0, x1, y1 = cx + br * math.cos(a0), cy + br * math.sin(a0), cx + br * math.cos(a1), cy + br * math.sin(a1)
        out.append(f'<path d="M{x0:.2f},{y0:.2f} A{br},{br} 0 {1 if a1 - a0 > math.pi else 0} 1 {x1:.2f},{y1:.2f}" '
                   f'class="grp"><title>{e(name)}: ${v:,.2f}</title></path>')
    note = "".join(f'<text x="{cx}" y="{cy + r + 70 + 20 * j}" text-anchor="middle" class="gnote">▬ {e(n)} · ${g[2]:,.2f} '
                   f'({g[2] / total * 100:.1f}%)</text>' for j, (n, g) in enumerate(grp.items()))
    return (f'<svg class="pie" viewBox="-30 0 580 {460 + 20 * max(len(grp) - 1, 0)}" role="group" aria-label="Pie chart: {e(label)}">'
            f'{"".join(paths)}{"".join(out)}{note}</svg>')


def render(parts: list[dict], as_of: str) -> str:
    e = html.escape
    tv, ti = sum(p["value"] for p in parts), sum(p["invested"] for p in parts)
    legend, rows, seen = "", "", set()
    for i, p in enumerate(parts):
        g = p.get("group")
        if g and g not in seen:  # group header: legend label and a subtotal row in the table
            seen.add(g)
            gv = sum(q["value"] for q in parts if q.get("group") == g)
            gi = sum(q["invested"] for q in parts if q.get("group") == g)
            legend += f'<li class="lg">{e(g)}:</li>'
            rows += (f'<tr class="gh"><td>{e(g)}</td><td></td><td class="n">${gv:,.2f}</td><td class="n">{gv / tv * 100:.1f}%</td>'
                     f'<td class="n">${gi:,.2f}</td><td class="n">{gi / ti * 100:.1f}%</td></tr>')
        legend += f'<li><span class="sw" style="background:var(--series-{i + 1})"></span>{e(p["name"])}</li>'
        rows += (f'<tr{" class=gi" if g else ""}><td><span class="sw" style="background:var(--series-{i + 1})"></span>{e(p["name"])}</td>'
                 f'<td>{e(p["account"])}</td><td class="n">${p["value"]:,.2f}</td><td class="n">{p["value"] / tv * 100:.1f}%</td>'
                 f'<td class="n">${p["invested"]:,.2f}</td><td class="n">{p["invested"] / ti * 100:.1f}%</td></tr>')
    rows += (f'<tr class="tot"><td>Total</td><td></td><td class="n">${tv:,.2f}</td><td class="n">100.0%</td>'
             f'<td class="n">${ti:,.2f}</td><td class="n">100.0%</td></tr>')
    manual = [m for p in parts for m in p.get("manual", [])]
    stamp = live.stamp()
    sub = (f"IBKR shares and cash as of {as_of}, live prices: {stamp}" if stamp else f"IBKR as of {as_of} (latest statement)") + "".join(
        f" · {'Capital.com' if lbl == 'capital.com' else lbl} cash synced from its API ({d}), not reconciled"
        for lbl, d in manual) + " · USD"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Portfolio allocation</title>
<style>
.viz-root{{color-scheme:light;--surface-1:#fcfcfb;--text-primary:#0b0b0b;--text-secondary:#52514e;--text-muted:#76756f;
 --grid:#e4e3df;--series-1:#2a78d6;--series-2:#eb6834;--series-3:#1baf7a;--series-4:#eda100;--series-5:#e87ba4;
 --series-6:#008300;--series-7:#6250d6;--series-8:#e34948}}
@media (prefers-color-scheme:dark){{:root:where(:not([data-theme="light"])) .viz-root{{color-scheme:dark;--surface-1:#1a1a19;
 --text-primary:#f0efec;--text-secondary:#c3c2b7;--text-muted:#9a998f;--grid:#383835;--series-1:#3987e5;--series-2:#d95926;
 --series-3:#199e70;--series-4:#c98500;--series-5:#d55181;--series-6:#008300;--series-7:#9085e9;--series-8:#e66767}}}}
:root[data-theme="dark"] .viz-root{{color-scheme:dark;--surface-1:#1a1a19;--text-primary:#f0efec;--text-secondary:#c3c2b7;
 --text-muted:#9a998f;--grid:#383835;--series-1:#3987e5;--series-2:#d95926;--series-3:#199e70;--series-4:#c98500;
 --series-5:#d55181;--series-6:#008300;--series-7:#9085e9;--series-8:#e66767}}
*{{box-sizing:border-box;margin:0}}
body{{background:var(--surface-1)}}
.viz-root{{background:var(--surface-1);color:var(--text-primary);min-height:100vh;padding:40px 24px;
 font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}}
.wrap{{max-width:1180px;margin:0 auto}}
h1{{font-size:18px;font-weight:600}}
h2{{font-size:15px;font-weight:600}}
.sub{{color:var(--text-secondary);font-size:13px;margin-top:4px}}
.legend{{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:6px 18px;margin:18px 0 8px;font-size:13px;color:var(--text-secondary)}}
.sw{{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:-1px}}
.charts{{display:grid;grid-template-columns:1fr 1fr;gap:24px 40px;margin-top:16px}}
@media (max-width:860px){{.charts{{grid-template-columns:1fr}}}}
.chart h2 span{{font-weight:400;color:var(--text-secondary)}}
.chart p{{color:var(--text-secondary);font-size:12px;margin-top:2px}}
svg{{display:block;width:100%;height:auto;overflow:visible}}
.slice{{stroke:var(--surface-1);stroke-width:2;stroke-linejoin:round;transition:opacity .12s;outline:none}}
svg.hovering .slice:not(.on){{opacity:.35}}
.leader{{stroke:var(--text-muted);stroke-width:1}}
.lab{{font-size:13px;font-weight:600;fill:var(--text-primary)}}
.val{{font-size:12px;fill:var(--text-secondary);font-variant-numeric:tabular-nums}}
.tip{{position:fixed;pointer-events:none;background:var(--surface-1);color:var(--text-primary);border:1px solid var(--grid);
 border-radius:6px;padding:8px 10px;font-size:12px;line-height:1.5;box-shadow:0 4px 14px rgba(0,0,0,.12);opacity:0;
 transition:opacity .08s;max-width:320px}}
.tip b{{font-size:13px}} .tip .m{{color:var(--text-secondary)}}
details{{margin-top:12px;font-size:13px}} summary{{cursor:pointer;color:var(--text-secondary)}}
table{{border-collapse:collapse;width:100%;margin-top:10px}}
td,th{{text-align:left;padding:6px 8px;border-bottom:1px solid var(--grid)}}
th{{font-weight:500;color:var(--text-secondary)}}
td.n,th.n{{text-align:right;font-variant-numeric:tabular-nums}}
tr.tot td{{font-weight:600;border-bottom:0}}
tr.gh td{{font-weight:600}} tr.gi td:first-child{{padding-left:26px}}
.legend .lg{{font-weight:600;color:var(--text-primary);margin-left:8px}}
.grp{{fill:none;stroke:var(--text-primary);stroke-width:4;stroke-linecap:round}}
.gnote{{font-size:13px;font-weight:600;fill:var(--text-primary)}}
</style></head>
<body><div class="viz-root"><div class="wrap">
<h1>Portfolio allocation</h1>
<p class="sub">{e(sub)}</p>
<ul class="legend">{legend}</ul>
<div class="charts">
<div class="chart"><h2>Current value <span>· ${tv:,.2f}</span></h2><p>Positions at market value</p>
{pie_svg(parts, "value", "Current value")}</div>
<div class="chart"><h2>Money put in <span>· ${ti:,.2f}</span></h2>
<p>Positions at cost basis: what you paid for the shares you still hold, incl. commissions</p>
{pie_svg(parts, "invested", "Money put in")}</div>
</div>
<details open><summary>Table view</summary><table>
<thead><tr><th>Holding</th><th>Account</th><th class="n">Current value</th><th class="n">Share</th>
<th class="n">Money put in</th><th class="n">Share</th></tr></thead>
<tbody>{rows}</tbody></table></details>
</div><div class="tip" id="tip" role="status"></div></div>
<script>
const tip=document.getElementById('tip');
document.querySelectorAll('svg.pie').forEach(svg=>{{
 const slices=svg.querySelectorAll('.slice');
 function show(el,x,y){{const d=JSON.parse(el.dataset.tip);svg.classList.add('hovering');
  slices.forEach(s=>s.classList.toggle('on',s===el));
  tip.innerHTML=`<b>${{d.name}}</b> <span class="m">· ${{d.what}}</span><br>${{d.value}} · ${{d.share}}<br><span class="m">${{d.detail}}</span>`;
  const w=tip.offsetWidth,h=tip.offsetHeight;tip.style.left=Math.min(x+14,innerWidth-w-8)+'px';
  tip.style.top=Math.max(8,y-h-12)+'px';tip.style.opacity=1}}
 function hide(){{svg.classList.remove('hovering');tip.style.opacity=0}}
 slices.forEach(s=>{{s.addEventListener('mousemove',ev=>show(s,ev.clientX,ev.clientY));s.addEventListener('mouseleave',hide);
  s.addEventListener('focus',()=>{{const b=s.getBoundingClientRect();show(s,b.left+b.width/2,b.top+b.height/2)}});
  s.addEventListener('blur',hide)}})}});
</script>{countdown.HTML}</body></html>
"""


def main() -> int:
    svc = PortfolioService(load_config())
    parts, as_of = entities(svc)
    OUT.write_text(render(parts, as_of), encoding="utf-8")
    tv, ti = sum(p["value"] for p in parts), sum(p["invested"] for p in parts)
    print(f"Wrote {OUT}  (IBKR as of {as_of})")
    print(f"  {'':<33}{'current value':>16}{'share':>8}{'money put in':>16}{'share':>8}")
    for p in parts:
        print(f"  {(p.get('group') or '')[:6]:<7}{p['name']:<26}{p['value']:>16,.2f}{p['value'] / tv * 100:>7.1f}%{p['invested']:>16,.2f}"
              f"{p['invested'] / ti * 100:>7.1f}%")
    print(f"  {'Total':<33}{tv:>16,.2f}{'':>8}{ti:>16,.2f}")
    if "--no-open" not in sys.argv and sys.platform == "darwin":
        subprocess.run(["open", str(OUT)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
