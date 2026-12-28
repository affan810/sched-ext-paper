# Experiment runner

How to run it: [AGENTS.md](../AGENTS.md). Why: [PUBLICATION_PLAN.md](../PUBLICATION_PLAN.md).

- `experiment.py` runs both experiments in the background, resumes after interruptions, and prints a report.
- `analyze.py` holds the statistics. `python3 rerun/experiment.py verify report.txt` checks a pasted report and recomputes them.

Commands and timing match the original 5600X scripts: `schbench -m 1 -t 2 -r 30`, `stress-ng --cpu N` started 5 seconds earlier and running for 40, schedulers with `--stats 5`, and a 1-minute load of 0.4 or less. Two things differ on purpose: the load gate applies before every run, and scheduler order is shuffled inside every repeat.

The trace measures from `sched_waking` to the switch onto a CPU. The older traces started at `sched_wakeup`, which fires slightly later, so the two are not directly comparable.

These scripts were written by Claude. If their results are used, the paper's AI-use disclosure must say so.
