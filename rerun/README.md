# 5600X re-run

Four schedulers (EEVDF, bpfland, lavd, scx_eevdf) at 12 and 24 hogs, with ten repeats each. Scheduler and load order is shuffled inside every repeat. That is 88 runs including 8 discarded warm-ups, roughly 5 to 6 hours, most of it waiting for the load average to fall.

Copy this folder to the 5600X, then:

1. Close other programs, stop any running scx service, and set the governor to `performance`.
2. `python3 run_sweep.py --out results --dry-run` shows the order.
3. `sudo python3 run_sweep.py --out results --check` checks the machine.
4. `sudo python3 run_sweep.py --out results` runs the sweep. The same command resumes after an interruption.
5. `sudo chown -R "$USER" results` makes the folder yours, because the sweep ran as root.
6. `python3 analyze.py results` writes `results/summary.md` and `results/table.tex`. The table has the same columns as Table I in the paper. Default-scheduler rows are replaced by it; the nice, SCHED_IDLE and short-slice rows come from the older batches and must be labelled as such.

Settings match the original 5600X scripts in the team repository (hogs start 5 s before schbench and run 40 s; load gate 0.4). Two things differ on purpose: the gate applies before every run, and scheduler order is shuffled.

## Sending the results back

Send everything, including the logs and any failures. Do not edit the files, and do not re-run a finished sweep to get different numbers.

After the sweep, from the repo's main folder:

```
git pull
git add rerun/results
git commit -m "Add interleaved 5600X sweep"
git push
```

After the trace experiment in `PUBLICATION_PLAN.md`, also from the main folder:

```
cp ~/Documents/p20/results_5600x/*split_* data/desktop5600x/
git add data/desktop5600x
git commit -m "Add schbench sleep trace runs"
git push
```

Then tell Affan it is pushed, and mention anything unusual, such as a crash, a reboot or other programs running. `failures.jsonl` lists any failed attempts; they must be mentioned in the paper. Do not add the `trial` folder.

These scripts were written by Claude and tested with real schbench and stress-ng in a Linux container, but loading sched_ext schedulers was only simulated. Read them before use, and add them to the AI-use disclosure if you use the results.
