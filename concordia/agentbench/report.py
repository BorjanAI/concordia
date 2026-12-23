"""The scoring report: plain text for people, CSV for spreadsheets."""
from __future__ import annotations

import csv
from pathlib import Path

from .grade import DIFFERENCE_HEADER, Grade

RULE = "-" * 78
SCORE_HEADER = ["agent", "section", "name", "expected", "right", "wrong", "missed", "extra", "value"]


def _amounts(g: Grade) -> str:
    return " | ".join(f"{c} {v:,.2f}" for c, v in g.cents_off.items()) or "-"


def agent_lines(g: Grade, run_info: dict | None = None) -> list[str]:
    right, total = g.exceptions
    out = [f"Exceptions  {right} of {total} right (same rows, same status and category)",
           f"  {'category':<18}{'expected':>9}{'right':>8}{'wrong':>8}{'missed':>8}"]
    out += [f"  {c.name:<18}{c.expected:>9}{c.right:>8}{c.wrong:>8}{c.missed:>8}" for c in g.categories.values()]
    out.append(f"  groupings that are not in the answer key: {g.extra_items}")
    out.append(f"Journals    {g.journals_right} of {g.journals_expected} right | {g.journals_wrong} wrong "
               f"({g.journal_status_wrong} with the wrong status) | {g.journals_missing} missing | "
               f"{g.journals_extra} extra")
    out.append(f"Amounts off {_amounts(g)}   (sum of journal-line differences, per currency)")
    out.append(f"Fee breaks  {g.fees_found} of {g.fees_expected} found | {g.fees_false} false alarms")
    problems = [f"{n} {k}" for k, n in g.rows.items() if n]
    out.append("Rows        " + (" | ".join(problems) if problems else "every row placed exactly once"))
    out.append(f"Format      {len(g.format_errors)} errors")
    out += [f"  {e}" for e in g.format_errors[:5]]
    if len(g.format_errors) > 5:
        out.append(f"  ... and {len(g.format_errors) - 5} more (see report.txt)")
    out.append(f"Controls    {g.controls_passed} of {len(g.controls)} pass")
    out += [f"  {'PASS' if c.ok else 'FAIL'}  {c.name}  ({c.passed}/{c.total})" for c in g.controls]
    if run_info:
        out.append("Run         " + run_line(run_info))
    out.append("Verdict     " + ("PERFECT - identical to the answer key" if g.perfect else "not perfect - see "
                                 "differences.csv"))
    return out


def run_line(info: dict) -> str:
    usage = info.get("usage") or {}
    bits = [f"model {info.get('model') or info.get('requested_model')}", f"effort {info.get('effort')}"]
    bits += [f"{k.replace('_', ' ')} {v:,}" for k, v in usage.items()]
    if "seconds" in info:
        bits.append(f"{info['seconds']:,.0f} s")
    return " | ".join(bits)


def summary_lines(results) -> list[str]:
    out = [f" {'Agent':<12}{'Exceptions':>11}{'Items':>10}{'Journals':>10}{'Fee breaks':>11}{'Controls':>10}  Verdict"]
    for r in results:
        if r.grade is None:
            out.append(f" {r.name:<12} FAILED: {r.failure}")
            continue
        g = r.grade
        out.append(f" {r.name:<12}{'%d/%d' % g.exceptions:>11}{'%d/%d' % g.items:>10}"
                   f"{'%d/%d' % (g.journals_right, g.journals_expected):>10}"
                   f"{'%d/%d' % (g.fees_found, g.fees_expected):>11}"
                   f"{'%d/%d' % (g.controls_passed, len(g.controls)):>10}  {'perfect' if g.perfect else '-'}")
    return out


def score_rows(name: str, g: Grade | None, failure: str = "", run_info: dict | None = None) -> list[list]:
    rows = []
    for k, v in (run_info or {}).items():
        if k == "usage":
            rows += [[name, "run", t, "", "", "", "", "", n] for t, n in v.items()]
        else:
            rows.append([name, "run", k, "", "", "", "", "", v])
    if g is None:
        return rows + [[name, "run", "failed", "", "", "", "", "", failure]]
    rows += [[name, "items", c.name, c.expected, c.right, c.wrong, c.missed, "", ""] for c in g.categories.values()]
    rows.append([name, "items", "groupings not in the answer key", "", "", "", "", g.extra_items, ""])
    rows.append([name, "journals", "journals", g.journals_expected, g.journals_right, g.journals_wrong,
                 g.journals_missing, g.journals_extra, ""])
    rows.append([name, "journals", "journals with the wrong status", "", "", "", "", "", g.journal_status_wrong])
    rows += [[name, "journals", f"amount off {c}", "", "", "", "", "", v] for c, v in g.cents_off.items()]
    rows.append([name, "fees", "fee breaks", g.fees_expected, g.fees_found, "", g.fees_expected - g.fees_found,
                 g.fees_false, ""])
    rows += [[name, "rows", k, "", "", "", "", "", v] for k, v in g.rows.items()]
    rows.append([name, "format", "format errors", "", "", "", "", "", len(g.format_errors)])
    rows += [[name, "controls", c.name, c.total, c.passed, c.total - c.passed, "", "", "PASS" if c.ok else "FAIL"]
             for c in g.controls]
    rows.append([name, "verdict", "perfect", "", "", "", "", "", "yes" if g.perfect else "no"])
    return rows


def write_scores(path: Path, rows) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(SCORE_HEADER)
        w.writerows(rows)


def write_differences(path: Path, g: Grade) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, DIFFERENCE_HEADER)
        w.writeheader()
        w.writerows(g.differences)


def write_agent_report(path: Path, title: str, g: Grade, run_info: dict | None = None) -> None:
    lines = [title, ""] + agent_lines(g, run_info)
    if len(g.format_errors) > 5:
        lines += ["", "All format errors:"] + [f"  {e}" for e in g.format_errors]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
