# 5600X re-run

Four schedulers (EEVDF, bpfland, lavd, scx_eevdf) at 12 and 24 hogs, with ten repeats each. Scheduler and load order is shuffled inside every repeat. That is 88 runs including 8 discarded warm-ups, roughly 5 to 6 hours, most of it waiting for the load average to fall.

Copy this folder to the 5600X, then:

1. Close other programs, stop any running scx service, and set the governor to `performance`.
2. `python3 run_sweep.py --out results --dry-run` shows the order.
3. `sudo python3 run_sweep.py --out results --check` checks the machine.
4. `sudo python3 run_sweep.py --out results` runs the sweep. The same command resumes after an interruption.
5. `python3 analyze.py results` writes `results/summary.md` and `results/table.tex`. The table has the same columns as Table I in the paper. Default-scheduler rows are replaced by it; the nice, SCHED_IDLE and short-slice rows come from the older batches and must be labelled as such.

Settings match the original 5600X scripts in the team repository (hogs start 5 s before schbench and run 40 s; load gate 0.4). Two things differ on purpose: the gate applies before every run, and scheduler order is shuffled.

Keep the whole `results` folder. `failures.jsonl` lists any failed attempts; mention them in the paper.

These scripts were written by Claude and tested with real schbench and stress-ng in a Linux container, but loading sched_ext schedulers was only simulated. Read them before use, and add them to the AI-use disclosure if you use the results.
