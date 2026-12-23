"""The benchmark task: a synthetic month, the folder an agent receives, and the answer key.

The agent gets one neutral folder - the platform ledger, the provider files, the lookup tables and TASK.md - in the
state of a working day: the corrected re-issue of one file has arrived, one provider's file for one day has not.
Nothing in the folder says which problems were planted. The answer key is the engine's own result on a fresh copy of
the same files, so an agent that edits the task files cannot change it.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path

from .. import pipeline, synth
from ..model import Kind, LedgerType, clock
from ..rules import RULES_DIR, load_rules
from .brief import task_markdown

MONTH = "2025-03"
SIZES = ("small", "full")
MARKER = "task.json"


class _SmallWorld(synth._World):
    """The demo month with every planted problem, at about a twentieth of the volume: small enough for a model to
    read the whole task in one request. The generator itself is not changed."""

    def account_day(self, provider, acct, start, hours, deposits, withdrawals, style, delay, scale) -> None:
        if self.rnd.random() < 0.55:                       # most merchant accounts are quiet on most days
            return
        payouts = (0, 1) if withdrawals[1] else (0, 0)
        super().account_day(provider, acct, start, hours, (1, 2), payouts, style, delay, scale)

    def treasury(self, provider, acct, d, scale) -> None:
        if provider == synth.QUILL or d.weekday() == 0:    # weekly sweeps instead of daily ones
            super().treasury(provider, acct, d, scale)

    def anomalies(self) -> None:
        super().anomalies()
        a = self.account
        # a cancellation of a payout that was requested last month -> flagged
        self.add_ledger(LedgerType.PAYOUT_CANCELLED, synth.CARD, a(synth.CARD, "GBP"), self.at(3, 10), 85,
                        self.ref("W"))
        # a voucher sold on the day whose file has not arrived -> file missing
        tz = clock(self.rules.providers[synth.TALLY].clock_offset)
        ts = datetime.combine(self.missing_day(), time(11), tzinfo=tz)
        ref = self.ref("D")
        self.add_ledger(LedgerType.DEPOSIT, synth.TALLY, a(synth.TALLY, "CAD"), ts, 50, ref)
        self.add_psp(synth.TALLY, a(synth.TALLY, "CAD"), ts + timedelta(seconds=30), Kind.DEPOSIT, 50, ref)
        # a payout requested on the last evening of the month and paid the next morning -> in transit
        ref = self.ref("W")
        self.add_ledger(LedgerType.PAYOUT_REQUESTED, synth.CARD, a(synth.CARD, "EUR"), self.at(self.last.day, 22),
                        -140, ref)
        self.add_psp(synth.CARD, a(synth.CARD, "EUR"), self.at(self.last.day, 22) + timedelta(hours=11),
                     Kind.WITHDRAWAL, -140, ref)

    def write(self, out: Path) -> dict:
        stats = super().write(out)
        # A provider sends a file even on a day without activity: only the planted file is missing.
        inbox = Path(out) / "inbox"
        present = {(x.txn.provider, x.txn.day) for x in self.psp if self.first <= x.txn.day <= self.last}
        d = self.first
        while d <= self.last:
            for p in self.rules.providers.values():
                expected = p.publishes_weekends or d.weekday() < 5
                if not expected or (p.name == synth.TALLY and d == self.missing_day()):
                    continue
                if p.name == synth.LUMEN:                  # one document per merchant account and day
                    for acct in (a for a in self.rules.accounts.values() if a.provider == p.name):
                        path = inbox / "lumen" / f"lumen_{acct.account_id}_{d}.json"
                        if not path.exists():
                            self._lumen(path, acct.account_id, d, [])
                elif (p.name, d) in present:
                    continue
                elif p.name == synth.CARD:
                    self._cardinal(inbox / "cardinal" / f"cardinal_settlement_{d}.csv", [])
                elif p.name == synth.QUILL:
                    self._quill(inbox / "quill" / f"quill_transactions_{d + timedelta(days=1)}.csv", [])
                elif p.name == synth.TALLY:
                    self._tally(inbox / "tally" / f"TALLY_{d:%Y%m%d}.txt", [])
            d += timedelta(days=1)
        return stats


def _generate(out: Path, size: str, seed: int) -> str:
    """Write the month into out/inbox and out/late. Returns the name of the file that is held back (missing)."""
    if size not in SIZES:
        raise ValueError(f"size must be one of {', '.join(SIZES)}")
    rules = load_rules()
    year, month = (int(x) for x in MONTH.split("-"))
    world = (_SmallWorld if size == "small" else synth._World)(rules, year, month, seed)
    world.base()
    world.anomalies()
    world.write(out)
    return f"TALLY_{world.missing_day():%Y%m%d}.txt"


@dataclass
class Task:
    """What an agent receives. `answer_dir` is where an agent may write its CSV files instead of returning them."""
    folder: Path
    size: str
    seed: int
    answer_dir: Path | None = None

    @property
    def files(self) -> Path:
        return self.folder / "files"

    @property
    def rules_dir(self) -> Path:
        return self.folder / "rules"

    @property
    def brief_path(self) -> Path:
        return self.folder / "TASK.md"

    def file_list(self) -> list[Path]:
        return sorted(p for p in self.files.rglob("*") if p.is_file())


def _safe_to_replace(folder: Path) -> bool:
    return not folder.exists() or (folder / MARKER).exists() or not any(folder.iterdir())


def make(folder, size: str = "small", seed: int = 7) -> Task:
    """Write a fresh task folder. An existing folder is replaced only if it is an earlier task folder."""
    folder = Path(folder)
    if not _safe_to_replace(folder):
        raise SystemExit(f"{folder} exists and is not a benchmark task folder - choose another --out.")
    if folder.exists():
        shutil.rmtree(folder)
    with tempfile.TemporaryDirectory(prefix="concordia-agent-bench-") as tmp:
        src = Path(tmp)
        held_back = _generate(src, size, seed)
        files = folder / "files"
        shutil.copytree(src / "inbox", files)
        for p in sorted((src / "late").rglob("*")):        # the corrected re-issue has arrived, the late file not
            if p.is_file() and p.name != held_back:
                dest = files / p.relative_to(src / "late")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, dest)
    rules = folder / "rules"
    rules.mkdir(parents=True)
    for p in sorted(RULES_DIR.glob("*.csv")):
        shutil.copyfile(p, rules / p.name)
    (folder / "TASK.md").write_text(task_markdown(), encoding="utf-8")
    (folder / MARKER).write_text(json.dumps({"benchmark": "concordia agent-bench", "format": 1, "size": size,
                                             "seed": seed, "month": MONTH}, indent=1), encoding="utf-8")
    return Task(folder, size, seed)


def open_task(folder) -> Task:
    """An existing task folder (for grading an answer an outside agent wrote into it)."""
    folder = Path(folder)
    try:
        meta = json.loads((folder / MARKER).read_text(encoding="utf-8"))
        return Task(folder, meta["size"], int(meta["seed"]))
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"{folder} is not a benchmark task folder ({MARKER} missing or unreadable): {exc}")


def answer_key(task: Task) -> pipeline.Result:
    """The engine's result on a fresh copy of the task - never on the folder the agent worked in."""
    with tempfile.TemporaryDirectory(prefix="concordia-agent-bench-key-") as tmp:
        fresh = make(Path(tmp) / "task", task.size, task.seed)
        return pipeline.run([fresh.files], load_rules())


def changed_files(task: Task) -> list[str]:
    """Task files that differ from a fresh copy: an agent should only read them."""
    def contents(t: Task) -> dict:
        return {p.relative_to(t.folder).as_posix(): p.read_bytes()
                for sub in (t.files, t.rules_dir) if sub.is_dir() for p in sub.rglob("*") if p.is_file()}

    with tempfile.TemporaryDirectory(prefix="concordia-agent-bench-check-") as tmp:
        want = contents(make(Path(tmp) / "task", task.size, task.seed))
    got = contents(task)
    return sorted(n for n in set(want) | set(got) if want.get(n) != got.get(n))
