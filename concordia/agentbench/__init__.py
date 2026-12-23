"""An AI-agent benchmark built on Concordia.

`python -m concordia agent-bench` generates a synthetic month (planted problems included), hands an agent the
provider files, the platform ledger and the lookup tables, and grades the agent's matches, exceptions, journals and
fee breaks automatically: item by item against the engine's own answer, and with the controls in checks.py.

    task.py      the task folder and the answer key
    brief.py     TASK.md - the rules the agent must follow and the answer format
    answer.py    reading and writing answers (three CSV files)
    agents.py    the agent interface and the offline baselines (engine, naive)
    claude.py    an optional agent that asks Claude through the Messages API (standard library only)
    grade.py     the grader
    report.py    the plain-text and CSV reports
    command.py   the command line

See docs/AGENT_BENCHMARK.md.
"""
