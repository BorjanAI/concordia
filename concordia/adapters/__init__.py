"""Readers ("adapters"): one small module per provider file format, all producing the common ProviderTxn layout.

Adding a provider = adding one module here and one line to the lookup tables. The matching engine, the fee check
and the journal builder never change.

Each reader module has:
    NAME                      the provider it reads
    matches(path, head)       True when it recognises the file (by its header, never by guessing)
    file_day(path)            the day the file stands for (coverage)
    read(path, rules)         the rows, in the common layout
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from . import cardinal, lumen, quill, tally

READERS = [cardinal, quill, lumen, tally]


@dataclass
class FileInfo:
    provider: str
    path: Path
    day: date | None
    rows: int


@dataclass
class LoadResult:
    rows: list = field(default_factory=list)
    files: list = field(default_factory=list)
    unknown: list = field(default_factory=list)       # files no reader recognised: reported, never guessed
    errors: list = field(default_factory=list)        # (path, message): one bad file never stops the run
    replaced: int = 0                                 # rows re-issued in a newer file (the newer file wins)


def head(path: Path, size: int = 4096) -> str:
    with open(path, "rb") as fh:
        return fh.read(size).decode("utf-8", errors="replace").lstrip("\ufeff")


def detect(path: Path):
    text = head(path)
    return next((r for r in READERS if r.matches(path, text)), None)


def load_folders(folders, rules) -> LoadResult:
    res, found = LoadResult(), []
    for folder in folders:
        for path in sorted(Path(folder).rglob("*")):
            if not path.is_file() or path.name.startswith("platform_ledger"):
                continue
            reader = detect(path)
            if reader is None:
                res.unknown.append(path)
                continue
            try:
                rows = reader.read(path, rules)
            except Exception as exc:          # reported and skipped; every other file still loads
                res.errors.append((path, f"{type(exc).__name__}: {exc}"))
                continue
            day = reader.file_day(path)
            res.files.append(FileInfo(reader.NAME, path, day, len(rows)))
            found.append((day or date.min, path.name, rows))
    # The same transaction in two files (a corrected re-issue, a weekly file repeating the dailies): newest file wins.
    newest = {}
    for _, _, rows in sorted(found, key=lambda x: (x[0], x[1])):
        for r in rows:
            key = (r.provider, r.provider_id)
            res.replaced += key in newest
            newest[key] = r
    for r in newest.values():
        account = rules.accounts.get(r.account)
        if account is None:
            res.errors.append((Path(r.source_file), f"merchant account {r.account} is not in accounts.csv"))
            continue
        res.rows.append(replace(r, entity=account.entity))
    return res
