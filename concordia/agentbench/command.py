"""python -m concordia agent-bench - generate the task, run the agents, grade them, write the report."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import report
from . import task as tasks
from .agents import AgentError, load
from .answer import Answer
from .claude import DEFAULT_EFFORT, DEFAULT_MODEL, EFFORTS, scrub
from .grade import Grade, grade

OWN_FILES = ("report.txt", "differences.csv", "reply.txt", "run.json")
RESERVED = ("task", "outside-task", "graded")


@dataclass
class Outcome:
    name: str
    description: str
    grade: Grade | None
    failure: str = ""
    run_info: dict | None = None
    seconds: float = 0.0


def add_arguments(p) -> None:
    p.add_argument("--agent", action="append", metavar="NAME",
                   help="engine, naive, claude or package.module:ClassName - repeat for several "
                        "(default: engine and naive)")
    p.add_argument("--size", choices=tasks.SIZES, default="small",
                   help="small = about 260 ledger rows (default); full = the demo month, over 7,000 rows")
    p.add_argument("--seed", type=int, default=7, help="a different seed gives a different month (default 7)")
    p.add_argument("--out", type=Path, default=Path("concordia-output") / "agent-bench",
                   help="where the task, the answers and the reports go (default concordia-output/agent-bench)")
    p.add_argument("--model", default=DEFAULT_MODEL, help=f"for --agent claude (default {DEFAULT_MODEL})")
    p.add_argument("--effort", choices=EFFORTS, default=DEFAULT_EFFORT,
                   help=f"for --agent claude (default {DEFAULT_EFFORT})")
    p.add_argument("--task-only", action="store_true",
                   help="only write a task folder for an outside agent (OUT/outside-task)")
    p.add_argument("--grade", type=Path, metavar="TASK_FOLDER",
                   help="grade the answer an outside agent wrote into TASK_FOLDER/answer")


def run(args) -> int:
    if args.grade:
        return grade_folder(args.grade, args.out / "graded")
    if args.task_only:
        return task_only(args.out / "outside-task", args.size, args.seed)
    try:
        agents = [load(spec, model=args.model, effort=args.effort) for spec in (args.agent or ["engine", "naive"])]
        for agent in agents:
            if hasattr(agent, "check"):
                agent.check()
    except AgentError as exc:
        print(f"Nothing run: {scrub(str(exc))}")
        return 2

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    task = tasks.make(out / "task", args.size, args.seed)
    truth = tasks.answer_key(task)
    shown = []

    def say(*lines: str) -> None:
        shown.extend(lines)
        print("\n".join(lines), flush=True)

    say(*header(task, truth, args.size, args.seed))
    outcomes, used = [], set()
    for agent in agents:
        name = _folder_name(getattr(agent, "name", "") or "agent", used)
        folder = out / name
        _clear(folder)
        task.answer_dir = folder / "answer"
        description = getattr(agent, "description", "") or ""
        say("", f"[{name}] {description}".rstrip() + " ...")
        outcome = _run_one(agent, name, description, task, truth, folder)
        outcomes.append(outcome)
        if outcome.grade is None:
            say(f"      FAILED: {outcome.failure}")
        else:
            say(f"      answered in {outcome.seconds:,.1f} s",
                *("      " + line for line in report.agent_lines(outcome.grade, outcome.run_info)))

    say("", report.RULE, " Summary", report.RULE, *report.summary_lines(outcomes), report.RULE,
        f" Task folder: {task.folder}", f" Scores:      {out / 'scores.csv'}",
        " Per agent:   answer/, report.txt, differences.csv in each agent's folder", report.RULE)
    (out / "summary.txt").write_text("\n".join(shown) + "\n", encoding="utf-8")
    report.write_scores(out / "scores.csv", [row for o in outcomes
                                             for row in report.score_rows(o.name, o.grade, o.failure, o.run_info)])
    return 1 if any(o.grade is None for o in outcomes) else 0


def _run_one(agent, name, description, task, truth, folder) -> Outcome:
    started = time.perf_counter()
    try:
        answer = agent.solve(task)
        if answer is not None:                             # returned: write it, then read it back like any other
            answer.write(task.answer_dir)
        graded_answer = Answer.read(task.answer_dir)
        graded_answer.errors = list(getattr(agent, "format_notes", []) or []) + \
            list(getattr(answer, "errors", []) or []) + graded_answer.errors
        failure = ""
    except AgentError as exc:
        failure = scrub(str(exc))
    except Exception as exc:                               # a broken agent is a failed run, not a crash
        failure = scrub(f"{type(exc).__name__}: {exc}")
    run_info = dict(getattr(agent, "run_info", {}) or {}) or None
    folder.mkdir(parents=True, exist_ok=True)
    if getattr(agent, "reply_text", ""):
        (folder / "reply.txt").write_text(agent.reply_text, encoding="utf-8")
    if run_info:
        (folder / "run.json").write_text(json.dumps(run_info, indent=1), encoding="utf-8")
    if failure:
        return Outcome(name, description, None, failure, run_info)
    seconds = time.perf_counter() - started
    g = grade(graded_answer, truth, name)
    report.write_agent_report(folder / "report.txt", f"{name}: {description}", g, run_info)
    report.write_differences(folder / "differences.csv", g)
    return Outcome(name, description, g, "", run_info, seconds)


def header(task, truth, size: str, seed: int) -> list[str]:
    exceptions = len(truth.exceptions)
    held = sum(j.status == "held" for j in truth.journals)
    return [report.RULE, f" CONCORDIA agent benchmark - {size} month, seed {seed} (synthetic data)", report.RULE,
            f" Task        {len(truth.ledger_all):,} ledger rows | "
            f"{len(truth.provider_rows) - len(truth.settlements):,} provider rows "
            f"(+{len(truth.settlements)} treasury movements) in {len(task.file_list()):,} files | "
            f"{len(truth.rules.providers)} providers, {len(truth.rules.providers)} formats",
            f" Answer key  {len(truth.items) + len(truth.other_adjustments):,} items, {exceptions} of them exceptions | "
            f"{sum(1 for j in truth.journals if j.lines):,} journals ({held} held) | {len(truth.fee_issues)} fee breaks",
            " Graded on   items by category, journal lines to the cent, fee breaks, and the 6 controls in checks.py"]


def task_only(folder: Path, size: str, seed: int) -> int:
    if any((folder / "answer").glob("*.csv")):
        print(f"{folder} already holds an answer. Grade it first (--grade), or delete the folder to start again.")
        return 2
    task = tasks.make(folder, size, seed)
    (task.folder / "answer").mkdir(exist_ok=True)
    print(f"Task folder written: {task.folder}\n"
          f"Give an agent that folder. It reads TASK.md and writes its answer into {task.folder / 'answer'}.\n"
          f"Then grade it with:  python -m concordia agent-bench --grade \"{task.folder}\"")
    return 0


def grade_folder(folder: Path, out: Path) -> int:
    task = tasks.open_task(folder)
    truth = tasks.answer_key(task)
    changed = tasks.changed_files(task)
    g = grade(Answer.read(task.folder / "answer"), truth, "outside agent")
    head = header(task, truth, task.size, task.seed)
    lines = head + ["", f"[outside agent] answer in {task.folder / 'answer'}"]
    if changed:
        lines.append(f"      WARNING: {len(changed)} task file(s) differ from the original - graded against the "
                     f"original: {', '.join(changed[:5])}")
    lines += ["      " + line for line in report.agent_lines(g)]
    print("\n".join(lines))
    out.mkdir(parents=True, exist_ok=True)
    report.write_agent_report(out / "report.txt", f"outside agent: {task.folder}", g)
    report.write_differences(out / "differences.csv", g)
    report.write_scores(out / "scores.csv", report.score_rows("outside agent", g))
    print(f"\nReport: {out / 'report.txt'}")
    return 0


def _folder_name(name: str, used: set) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-.") or "agent"
    if base in RESERVED:
        base = f"agent-{base}"
    candidate, n = base, 2
    while candidate in used:
        candidate, n = f"{base}-{n}", n + 1
    used.add(candidate)
    return candidate


def _clear(folder: Path) -> None:
    """Remove this tool's own output from an earlier run - and nothing else."""
    for name in OWN_FILES:
        (folder / name).unlink(missing_ok=True)
    for name in ("items", "journals", "fee_issues"):
        (folder / "answer" / f"{name}.csv").unlink(missing_ok=True)
