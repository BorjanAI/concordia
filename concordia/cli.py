"""Command line.

    python -m concordia demo                 a synthetic month, end to end: files -> reconciliation -> journals -> ERP
    python -m concordia run FOLDER...        reconcile folders of files (platform_ledger_*.csv + provider files)
    python -m concordia run FOLDER... --post the same, then post the ready journals to the ERP - built to run
                                             unattended on a schedule (cron / Windows Task Scheduler)
    python -m concordia benchmark --rows N   generate N synthetic transactions and time the whole run
    python -m concordia agent-bench          an AI-agent benchmark: an agent reconciles a synthetic month and is graded
                                             automatically (see docs/AGENT_BENCHMARK.md)
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import checks, erp as erp_mod, pipeline, report, synth
from .agentbench import command as agent_bench
from .posting import FakeERP, Poster
from .rules import load_rules

RULE = "-" * 78


def _say(step: str, text: str) -> None:
    print(f"\n[{step}] {text}")


def _indent(lines) -> None:
    for line in lines:
        print("      " + line)


def demo(out: Path, month: str, seed: int, assets: Path | None) -> int:
    rules = load_rules()
    data = out / "data"
    if data.exists():
        shutil.rmtree(data)
    out.mkdir(parents=True, exist_ok=True)
    stats = synth.generate(data, month, seed, rules)

    print(RULE)
    print(" CONCORDIA - payment reconciliation and ERP journal automation (synthetic demo)")
    print(RULE)
    _say("1", f"Generated a synthetic month ({month}, seed {seed}): {stats['ledger_rows']:,} ledger rows, "
              f"{stats['provider_rows']:,} provider rows in {stats['files']} files from 4 providers in 4 formats")

    res = pipeline.run([data / "inbox"], rules)
    _say("2", "Morning run - read, reconcile, check fees, build journals")
    _indent(report.summary(res))

    poster, erp = Poster(out / "erp_state.json", fresh=True), FakeERP()
    poster.sync(res.journals)
    ready = sorted(k for k, s in poster.state.items() if s["status"] == "ready")
    victim = ready[len(ready) // 2]
    erp.time_out_on.add(victim)
    first = poster.post(erp)
    if assets:
        assets.mkdir(parents=True, exist_ok=True)
        (assets / "coverage.svg").write_text(report.coverage_svg(
            res, poster, f"{stats['missing_file']}: file missing, journal held | purple: the ERP did not answer | "
                         f"dots: tickets | grey: provider does not publish on weekends"), encoding="utf-8")
    _say("3", f"Import to the ERP: {first.sent} journals posted | {first.held} held (provider file missing) | "
              f"{first.timed_out} timed out")
    _indent([f"'{poster.state[victim]['title']}': the ERP did not answer -> status 'unknown'.",
             "Concordia never re-sends it on its own: a person checks the ERP first."])

    again = poster.post(erp)
    _say("4", f"Import pressed again: {again.sent} journals posted - nothing is ever posted twice")

    poster.release(victim)
    released = poster.post(erp)
    _say("5", f"A person checked the ERP (journal not there) and released it: {released.sent} posted")

    report.dashboard(res, out / "dashboard_before_late_files.html", poster,
                     caption="Morning run - before the late files arrive")

    res2 = pipeline.run([data / "inbox", data / "late"], rules)
    sync = poster.sync(res2.journals)
    late = poster.post(erp)
    _say("6", f"Late files arrive: {stats['missing_file']} (was missing) and a corrected {stats['corrected_file']} file")
    _indent([f"{res2.load.replaced} re-issued rows replaced by the newer file (newest file wins)",
             f"{sync.new_or_updated} held journal(s) now complete -> ready",
             f"{sync.corrections} journal(s) already in the ERP changed -> correction journal(s) with the difference only",
             f"Import: {late.sent} posted"])
    _indent(report.summary(res2)[3:5])

    controls = checks.run(res2, poster, erp)
    _say("7", "Controls")
    for c in controls:
        print(f"      {'PASS' if c.ok else 'FAIL'}  {c.name}  ({c.passed}/{c.total})")

    report.dashboard(res2, out / "dashboard.html", poster, controls, caption="End of day - all files in")
    report.exports(res2, out / "exports", poster)
    print(f"\n{RULE}\n Dashboard: {out / 'dashboard.html'}\n Exports:   {out / 'exports'}\n{RULE}")
    return 0 if all(c.ok for c in controls) else 1


class _Lock:
    """One run at a time: a scheduled run never overlaps another run on the same output folder."""

    def __init__(self, path: Path, stale_hours: float = 6):
        self.path, self.stale_hours, self.fd = path, stale_hours, None

    def __enter__(self):
        if self.path.exists() and time.time() - self.path.stat().st_mtime > self.stale_hours * 3600:
            print(f"Removing a stale lock older than {self.stale_hours:g} h: {self.path}")
            self.path.unlink()
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return None
        os.write(self.fd, f"pid {os.getpid()} started {datetime.now():%Y-%m-%d %H:%M:%S}".encode())
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
            self.path.unlink(missing_ok=True)


def run(folders: list[Path], out: Path, post: bool = False, erp_kind: str = "file", erp_url: str | None = None) -> int:
    out.mkdir(parents=True, exist_ok=True)
    with _Lock(out / ".concordia.lock") as lock:
        if lock is None:
            print(f"Another run is still busy on {out} (lock file .concordia.lock). Nothing done.")
            return 3
        res = pipeline.run(folders)
        print("\n".join(report.summary(res)))
        controls = checks.run(res)
        for c in controls:
            print(f"{'PASS' if c.ok else 'FAIL'}  {c.name}  ({c.passed}/{c.total})")
        poster = None
        if post:
            if not all(c.ok for c in controls):
                print("A control failed - nothing posted. Fix the cause and run again.")
            else:
                poster = Poster(out / "erp_state.json")
                sync = poster.sync(res.journals)
                erp = erp_mod.connector(erp_kind, out, erp_url, res.rules)
                rep = poster.post(erp)
                print(f"Posted to the {erp.name}: {rep.sent} sent | {rep.rejected} rejected (back to ready, reason kept) | "
                      f"{rep.timed_out} no answer (status unknown - check the ERP) | {rep.held} held | "
                      f"{sync.corrections} correction journal(s)")
                if hasattr(erp, "balance"):
                    controls = checks.run(res, poster, erp)
                    for c in controls[len(controls) - 2:]:
                        print(f"{'PASS' if c.ok else 'FAIL'}  {c.name}  ({c.passed}/{c.total})")
        report.dashboard(res, out / "dashboard.html", poster, checks=controls)
        report.exports(res, out / "exports", poster)
        print(f"Dashboard: {out / 'dashboard.html'}")
        return 0 if all(c.ok for c in controls) else 1


def _peak_memory_mb() -> float:
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024
    except ImportError:                                    # Windows
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        c = Counters()
        c.cb = ctypes.sizeof(Counters)
        current = ctypes.windll.kernel32.GetCurrentProcess
        current.restype = wintypes.HANDLE
        info = ctypes.windll.psapi.GetProcessMemoryInfo
        info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        info(current(), ctypes.byref(c), c.cb)
        return c.PeakWorkingSetSize / (1024 * 1024)


def benchmark(rows: int, keep: Path | None = None) -> int:
    """Scale test: a synthetic month with about `rows` platform transactions, from files to posted journals."""
    rules = load_rules()
    scale = max(1, round(rows / 7325))                     # the demo month has 7,325 ledger rows
    folder = keep or Path(tempfile.mkdtemp(prefix="concordia-benchmark-"))
    try:
        t0 = time.perf_counter()
        stats = synth.generate(folder / "data", "2025-03", 7, rules, scale=scale)
        t1 = time.perf_counter()
        res = pipeline.run([folder / "data" / "inbox", folder / "data" / "late"], rules)
        t2 = time.perf_counter()
        poster, erp = Poster(folder / "erp_state.json", fresh=True), FakeERP()
        poster.sync(res.journals)
        sent = poster.post(erp).sent
        controls = checks.run(res, poster, erp)
        t3 = time.perf_counter()
    finally:
        if keep is None:
            shutil.rmtree(folder, ignore_errors=True)
    total = len(res.ledger_all) + len(res.provider_rows)
    print(RULE)
    print(f" CONCORDIA benchmark - one synthetic month at {scale}x the demo volume")
    print(RULE)
    print(f" Platform transactions      {len(res.ledger_all):>12,}")
    print(f" Provider file rows         {len(res.provider_rows):>12,}   in {len(res.load.files):,} files")
    print(f" Rows reconciled            {total:>12,}")
    print(f" Read + match + fees + journals   {t2 - t1:8.1f} s   ({total / (t2 - t1):,.0f} rows a second)")
    print(f" Post + 8 controls                {t3 - t2:8.1f} s   ({sent:,} journals posted)")
    print(f" Controls passed            {sum(c.ok for c in controls):>12} / {len(controls)}")
    print(f" Peak memory (whole run)    {_peak_memory_mb():>12,.0f} MB")
    print(f" (generating the files took {t1 - t0:.1f} s, not counted)")
    print(RULE)
    return 0 if all(c.ok for c in controls) else 1


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="concordia", description="Payment reconciliation and ERP journal automation")
    sub = ap.add_subparsers(dest="command", required=True)
    d = sub.add_parser("demo", help="generate a synthetic month and run the whole flow end to end")
    d.add_argument("--out", type=Path, default=Path("demo-output"))
    d.add_argument("--month", default="2025-03")
    d.add_argument("--seed", type=int, default=7)
    d.add_argument("--assets", type=Path, default=None, help="also write the README images here")
    r = sub.add_parser("run", help="reconcile folders of files (and optionally post the journals)")
    r.add_argument("folders", type=Path, nargs="+")
    r.add_argument("--out", type=Path, default=Path("concordia-output"))
    r.add_argument("--post", action="store_true", help="post ready journals to the ERP if every control passes")
    r.add_argument("--erp", choices=["file", "rest"], default="file",
                   help="file = journal import files in OUT/erp-import (default); rest = an ERP journal API")
    r.add_argument("--erp-url", default=None, help="the ERP journal endpoint for --erp rest "
                                                   "(token in the CONCORDIA_ERP_TOKEN environment variable)")
    b = sub.add_parser("benchmark", help="time a synthetic month with ROWS platform transactions")
    b.add_argument("--rows", type=int, default=1_000_000)
    b.add_argument("--keep", type=Path, default=None, help="keep the generated files in this folder")
    a = sub.add_parser("agent-bench", help="an AI-agent benchmark: an agent reconciles a synthetic month and is "
                                           "graded automatically")
    agent_bench.add_arguments(a)
    args = ap.parse_args(argv)
    if args.command == "demo":
        return demo(args.out, args.month, args.seed, args.assets)
    if args.command == "benchmark":
        return benchmark(args.rows, args.keep)
    if args.command == "agent-bench":
        return agent_bench.run(args)
    return run(args.folders, args.out, args.post, args.erp, args.erp_url)


if __name__ == "__main__":
    raise SystemExit(main())
