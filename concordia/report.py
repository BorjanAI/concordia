"""Outputs: a console summary, an HTML dashboard, an SVG coverage map and CSV exports (Excel is only an export)."""
from __future__ import annotations

import csv
import html
from collections import Counter
from pathlib import Path

STATES = ["posted", "ready", "held", "check", "missing", "quiet", "none"]
COLORS = {"posted": "#16a34a", "ready": "#2563eb", "held": "#f59e0b", "check": "#9333ea", "missing": "#dc2626",
          "quiet": "#bbf7d0", "none": "#e5e7eb"}
LABELS = {"posted": "Posted to the ERP", "ready": "Ready to post", "held": "Held (file missing)",
          "check": "ERP did not answer", "missing": "Provider file missing", "quiet": "File in, no activity",
          "none": "No file expected"}


def cell_state(res, poster, provider, day) -> str:
    if res.coverage.get((provider, day)) == "missing":
        return "missing"
    journals = [j for j in res.journals if j.provider == provider and j.day == day]
    if not journals:
        return "none" if res.coverage.get((provider, day)) == "not expected" else "quiet"
    states = [poster.status(j.key) if poster else j.status for j in journals]
    if "held" in states:
        return "held"
    if any(s in ("sending", "unknown") for s in states):
        return "check"
    return "posted" if all(s == "imported" for s in states) else "ready"


def summary(res) -> list[str]:
    ld, items = res.load, res.items
    matched = Counter(i.method for i in items if i.status == "matched")
    cats = Counter(i.category for i in res.exceptions)
    held = sum(j.status == "held" for j in res.journals)
    customer_rows = len(res.provider_rows) - len(res.settlements)
    return [
        f"Files       {len(ld.files)} read by {len({f.provider for f in ld.files})} readers | "
        f"{len(ld.unknown)} not recognised (reported, left alone) | {len(ld.errors)} errors",
        f"Ledger      {len(res.ledger_all):,} rows | {len(res.ledger):,} provider payments | "
        f"{len(res.other_adjustments)} other adjustments (listed - not provider money)",
        f"Providers   {customer_rows:,} customer rows | {len(res.settlements)} treasury movements kept out",
        f"Matching    {sum(matched.values()):,} matched: by reference {matched['reference']:,} | "
        f"amount+date {matched['amount+date']} | amount+time {matched['amount+time']} | "
        f"{sum(i.status == 'netted' for i in items)} reversals netted",
        f"Exceptions  {cats['in transit']} in transit (month edges) | {cats['ticket']} tickets | "
        f"{cats['flagged']} flagged | {cats['file missing']} waiting for a file",
        f"Fees        {res.fees_checked:,} fees checked against the contract | "
        f"{len(res.fee_issues)} not per the schedule",
        f"Journals    {len(res.journals)} built | {len(res.journals) - held} ready | {held} held",
    ]


def coverage_svg(res, poster=None, caption: str = "") -> str:
    providers = list(res.rules.providers)
    days = res.days
    cw, ch, gap, left, top = 22, 26, 3, 178, 78
    width = left + len(days) * (cw + gap) + 14
    legend_y = top + len(providers) * (ch + gap) + 22
    height = legend_y + 26
    tickets = Counter((i.provider, i.day) for i in res.exceptions if i.category == "ticket")
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
           f'viewBox="0 0 {width} {height}" font-family="Segoe UI, Helvetica, Arial, sans-serif">',
           '<rect width="100%" height="100%" rx="12" fill="#ffffff" stroke="#e5e7eb"/>',
           f'<text x="16" y="28" font-size="15" font-weight="600" fill="#111827">'
           f'Coverage and posting status - {res.first:%B %Y} (synthetic data)</text>',
           f'<text x="16" y="46" font-size="11" fill="#6b7280">{html.escape(caption)}</text>']
    for i, d in enumerate(days):
        x = left + i * (cw + gap) + cw / 2
        colour = "#9ca3af" if d.weekday() >= 5 else "#374151"
        out.append(f'<text x="{x}" y="{top - 6}" font-size="9" text-anchor="middle" fill="{colour}">{d.day}</text>')
    for row, provider in enumerate(providers):
        y = top + row * (ch + gap)
        out.append(f'<text x="{left - 10}" y="{y + ch / 2 + 4}" font-size="12" text-anchor="end" fill="#111827">'
                   f'{html.escape(provider)}</text>')
        for i, d in enumerate(days):
            x = left + i * (cw + gap)
            state = cell_state(res, poster, provider, d)
            out.append(f'<rect x="{x}" y="{y}" width="{cw}" height="{ch}" rx="4" fill="{COLORS[state]}">'
                       f'<title>{html.escape(provider)} {d:%d %b}: {LABELS[state]}</title></rect>')
            if tickets[(provider, d)]:
                out.append(f'<circle cx="{x + cw / 2}" cy="{y + ch / 2}" r="4.5" fill="#ffffff" stroke="#111827" '
                           f'stroke-width="1.5"><title>{tickets[(provider, d)]} ticket(s)</title></circle>')
    x = 16
    for state in STATES:
        out.append(f'<rect x="{x}" y="{legend_y - 10}" width="12" height="12" rx="3" fill="{COLORS[state]}"/>')
        out.append(f'<text x="{x + 17}" y="{legend_y}" font-size="11" fill="#374151">{LABELS[state]}</text>')
        x += 17 + len(LABELS[state]) * 6 + 16
    out.append(f'<circle cx="{x + 6}" cy="{legend_y - 4}" r="4.5" fill="#ffffff" stroke="#111827" stroke-width="1.5"/>')
    out.append(f'<text x="{x + 17}" y="{legend_y}" font-size="11" fill="#374151">Ticket opened</text>')
    out.append("</svg>")
    return "\n".join(out)


def _table(headers, rows) -> str:
    head = "".join(f"<th>{html.escape(str(h))}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def dashboard(res, path: Path, poster=None, checks=None, caption: str = "") -> None:
    ex = sorted(res.exceptions, key=lambda i: (i.category, i.provider, i.day))
    matched = sum(i.status in ("matched", "netted") for i in res.items)
    posted = sum(1 for s in (poster.state.values() if poster else []) if s["status"] == "imported")
    cards = [("Ledger rows", f"{len(res.ledger_all):,}"),
             ("Provider rows", f"{len(res.provider_rows) - len(res.settlements):,}"),
             ("Matched", f"{matched / max(len(res.items), 1):.2%}"),
             ("Exceptions", f"{len(ex)}"),
             ("Journals posted" if poster else "Journals built", f"{posted if poster else len(res.journals)}"),
             ("Controls", f"{sum(c.ok for c in checks)}/{len(checks)} passed" if checks else "-")]
    card_html = "".join(f'<div class="card"><div class="v">{v}</div><div class="k">{k}</div></div>' for k, v in cards)
    exceptions = _table(["Category", "Status", "Provider", "Company", "Ccy", "Day", "Reference", "Platform",
                         "Provider", "Difference", "Note"],
                        [(i.category, i.status, i.provider, i.entity, i.currency, i.day, i.reference,
                          i.ledger_amount, i.provider_amount, i.difference, i.note) for i in ex])
    fees = _table(["Provider", "Day", "Reference", "Amount", "Fee charged", "Fee per contract", "Note"],
                  [(f.provider, f.day, f.reference, f.amount, f.fee, f.expected, f.note) for f in res.fee_issues])
    control_rows = "".join(f'<li class="{"ok" if c.ok else "bad"}">{"PASS" if c.ok else "FAIL"} &middot; '
                           f'{html.escape(c.name)} <span>{c.passed}/{c.total} {html.escape(c.detail)}</span></li>'
                           for c in (checks or []))
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Concordia - {res.first:%B %Y}</title>
<style>
body{{font-family:Segoe UI,Helvetica,Arial,sans-serif;margin:0;background:#f3f4f6;color:#111827}}
header{{background:linear-gradient(90deg,#0f172a,#1e3a8a);color:#fff;padding:18px 28px}}
header h1{{margin:0;font-size:20px}} header p{{margin:4px 0 0;color:#c7d2fe;font-size:13px}}
main{{padding:22px 28px}} section{{background:#fff;border-radius:12px;padding:16px 18px;margin-bottom:18px;
box-shadow:0 1px 2px rgba(0,0,0,.06)}} h2{{font-size:15px;margin:0 0 12px}}
.cards{{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin-bottom:18px}}
.card{{background:#fff;border-radius:12px;padding:14px;box-shadow:0 1px 2px rgba(0,0,0,.06)}}
.card .v{{font-size:22px;font-weight:600}} .card .k{{font-size:12px;color:#6b7280}}
table{{border-collapse:collapse;width:100%;font-size:12px}} th{{text-align:left;background:#f9fafb;color:#374151}}
th,td{{padding:6px 8px;border-bottom:1px solid #eef0f3}} ul{{margin:0;padding-left:0;list-style:none}}
li{{padding:6px 0;font-size:13px}} svg{{max-width:100%;height:auto}} li span{{color:#6b7280;font-size:12px}} .ok{{color:#15803d}} .bad{{color:#b91c1c}}
</style></head><body>
<header><h1>Concordia &middot; payment reconciliation &middot; {res.first:%B %Y}</h1>
<p>{html.escape(caption or 'Synthetic data - no real company, provider or customer')}</p></header>
<main><div class="cards">{card_html}</div>
<section><h2>Coverage and posting status</h2>{coverage_svg(res, poster)}</section>
<section><h2>Controls</h2><ul>{control_rows or '<li>Run with posting to see the controls.</li>'}</ul></section>
<section><h2>Exceptions ({len(ex)})</h2>{exceptions}</section>
<section><h2>Fees not per the contract ({len(res.fee_issues)})</h2>{fees}</section>
</main></body></html>"""
    path.write_text(page, encoding="utf-8")


def exports(res, folder: Path, poster=None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "journals.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["journal", "status", "date", "company", "currency", "account", "account_name", "debit",
                    "credit", "description"])
        for j in res.journals:
            status = poster.status(j.key) if poster else j.status
            for l in j.lines:
                w.writerow([j.title, status, j.day, j.entity, j.currency, l.account, res.rules.chart.get(l.account, ""),
                            l.amount if l.amount > 0 else "", -l.amount if l.amount < 0 else "", l.text])
    with open(folder / "exceptions.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["category", "status", "provider", "company", "currency", "day", "reference", "platform_amount",
                    "provider_amount", "difference", "note"])
        for i in sorted(res.exceptions, key=lambda i: (i.category, i.provider, i.day)):
            w.writerow([i.category, i.status, i.provider, i.entity, i.currency, i.day, i.reference, i.ledger_amount,
                        i.provider_amount, i.difference, i.note])
    with open(folder / "fee_exceptions.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["provider", "company", "currency", "day", "provider_id", "reference", "amount", "fee_charged",
                    "fee_per_contract", "difference", "note"])
        for f in res.fee_issues:
            w.writerow([f.provider, f.entity, f.currency, f.day, f.provider_id, f.reference, f.amount, f.fee,
                        f.expected, f.difference, f.note])
    with open(folder / "other_adjustments.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["row_id", "day", "company", "currency", "amount", "reason"])
        for r in res.other_adjustments:
            w.writerow([r.row_id, r.day, r.entity, r.currency, r.amount, r.reason])
