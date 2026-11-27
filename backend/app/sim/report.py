"""Self-contained, readable HTML report for one run (no external assets)."""
from __future__ import annotations

import html


def _fmt(v, kind: str = "") -> str:
    if v is None:
        return '<span class="na">unavailable</span>'
    if kind == "pct":
        return f"{v * 100:.1f}%"
    if kind == "min":
        return f"{v / 60:.1f} min"
    if kind == "inr":
        return f"₹{v:,.0f}"
    if isinstance(v, float):
        return f"{v:,.3f}" if abs(v) < 10 else f"{v:,.1f}"
    return html.escape(str(v))


def _bars(rows: list[dict], key: str, color: str, label: str) -> str:
    mx = max([r[key] for r in rows] + [1])
    w, h = 18, 120
    out = [f'<svg width="{len(rows) * (w + 4) + 40}" height="{h + 34}" role="img" aria-label="{label}">']
    for i, r in enumerate(rows):
        bh = r[key] / mx * h
        x = 30 + i * (w + 4)
        out.append(f'<rect x="{x}" y="{h - bh + 4}" width="{w}" height="{bh}" fill="{color}"><title>{r["hour"]}:00 {label} {r[key]}</title></rect>')
        out.append(f'<text x="{x + w / 2}" y="{h + 20}" font-size="10" text-anchor="middle">{r["hour"]}</text>')
    out.append(f'<text x="0" y="12" font-size="11">{mx}</text></svg>')
    return "".join(out)


def render_report(result: dict) -> str:
    m, k, a, hr = result["manifest"], result["kpis"], result["audit"], result["hourly"]
    rows = [
        ("On-time success (fixed window, from attempt)", _fmt(k["on_time_success"], "pct")),
        ("  … 10-min window (sensitivity)", _fmt(k["on_time_sensitivity"].get("600"), "pct")),
        ("  … 20-min window (sensitivity)", _fmt(k["on_time_sensitivity"].get("1200"), "pct")),
        ("Delivery time mean / median / p95", " / ".join(_fmt(k["delivery_time_s"][x], "min") for x in ("mean", "median", "p95"))),
        ("ETA error (mean absolute) / bias", f'{_fmt(k["eta_error_mean_abs_s"], "min")} / {_fmt(k["eta_bias_mean_s"], "min")}'),
        ("Attempts / accepted / delivered", f'{k["attempts"]} / {k["accepted"]} / {k["delivered"]}'),
        ("Refused capacity / refused stock / cancelled / unfinished",
         f'{k["refused_capacity"]} / {k["refused_stock"]} / {k["cancelled"]} / {k["unfinished"]}'),
        ("Orders per paid rider-hour", _fmt(k["orders_per_rider_hour"])),
        ("Utilisation (excl. return) / return-travel share", f'{_fmt(k["utilisation"], "pct")} / {_fmt(k["return_travel_share"], "pct")}'),
        ("Stock availability", _fmt(k["stock_availability"], "pct")),
        ("Cost per delivered order", _fmt(k["cost_per_delivered_inr"], "inr")),
        ("Workload fairness (CV of trips per scheduled hour)", _fmt(k["workload_fairness"]["trips_per_sched_hour_cv"])),
        ("Safety violations (independent audit)", _fmt(k["safety_violations"])),
        ("Dispatch decision latency p95 / p99 / max",
         " / ".join(_fmt(k["dispatch_latency_s"][x] * 1000 if k["dispatch_latency_s"][x] is not None else None) + " ms"
                    for x in ("p95", "p99", "max"))),
        ("Max active orders at once", _fmt(m["max_active_orders"])),
    ]
    table = "".join(f"<tr><th>{html.escape(a1)}</th><td>{b}</td></tr>" for a1, b in rows)
    audit_html = ("<p class='ok'>VALID — no violations.</p>" if a["valid"] else
                  f"<p class='bad'>INVALID — {a['violations']} violation(s): {html.escape(str(a['by_check']))}</p>"
                  f"<pre>{html.escape(str(a['examples'][:8]))}</pre>")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(m['run_id'])}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#12142b}}
table{{border-collapse:collapse;width:100%}}th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #e4e6f0;font-size:14px}}
th{{font-weight:500;color:#4a4f6a;width:55%}}.na{{color:#8a8fa8}}.ok{{color:#0b7a4e;font-weight:700}}.bad{{color:#b42332;font-weight:700}}
.box{{background:#fff3dc;border:1px solid #f6dca6;padding:10px 14px;border-radius:10px;font-size:13px}}code{{font-size:12px}}</style></head><body>
<h1>HyperSpeed simulation run</h1>
<p><b>{html.escape(m['run_id'])}</b> · scenario {m['scenario']} · seed {m['seed']} ({m['seed_class']}) · policy {m['policy']} ·
roster {m['roster_size']} · {m['wall_seconds']} s wall</p>
<p class="box">Synthetic demand, stock, picking and travel; may not match real operations. A simulation does not prove
real-world performance. This baseline is the reference for later work; it does not prove an improvement.</p>
<h2>Audit</h2>{audit_html}
<h2>KPIs</h2><table>{table}</table>
<h2>By hour</h2><p>Attempts</p>{_bars(hr, 'attempts', '#5b4cf0', 'attempts')}
<p>Delivered</p>{_bars(hr, 'delivered', '#12a26a', 'delivered')}
<p>Refused</p>{_bars(hr, 'refused', '#d63a4a', 'refused')}
<p>Riders on duty</p>{_bars(hr, 'riders_on_duty', '#c77700', 'riders on duty')}
<h2>Provenance</h2><table>
<tr><th>Tape SHA-256</th><td><code>{m['tape_sha256']}</code></td></tr>
<tr><th>Event log SHA-256</th><td><code>{m['event_log_sha256']}</code></td></tr>
<tr><th>Config</th><td>{m['config_version']} <code>{m['config_sha256'][:16]}</code></td></tr>
<tr><th>Code</th><td><code>{m['code']['commit']}</code>{' <b class="bad">+ uncommitted changes</b>' if m['code']['uncommitted_changes'] else ''}</td></tr>
<tr><th>Map / matrices</th><td><code>{m['map_clipped_sha256'][:16]}</code> · dry {m['matrices']['dry']['data_version']} · rain {m['matrices']['rain']['data_version']}</td></tr>
<tr><th>Stock conservation</th><td>{html.escape(str(m['stock_conservation']))}</td></tr>
</table></body></html>"""
