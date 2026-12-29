#!/usr/bin/env python3
"""Compute the derived numbers in the paper from rerun/results.

1. RPS relative to EEVDF, split into worker running time and requests per second of running time.
   Running time is an upper bound: 1 - run_delay - time in the 100 us sleep.
2. Upper bound on the share of the workers' run_delay that follows a recorded wakeup.
   Every wakeup counts as the upper edge of its histogram bucket.

Usage: python3 rerun/paper_tables.py
"""
import json
from pathlib import Path
from statistics import median

RESULTS = Path(__file__).resolve().parent / "results"
WORKERS = 2


def running_share(r):
    return 1 - r["worker_run_delay_ms_per_s"] / 1000 - r["rps_avg"] / WORKERS * r["sleep"] / 1e6


def wakeup_wait_share(r):
    name = f"{r['order']:03d}_trace_{r['sched']}_{r['hogs']}h_s{r['sleep']}_r{r['repeat']}.trace.json"
    for line in (RESULTS / "logs" / name).read_text().splitlines():
        if line.startswith("{") and json.loads(line)["type"] == "hist":
            hist = json.loads(line)["data"]["@us"]
            wait_us = sum(b["count"] * (b["max"] + 1) for kind in hist.values() for b in kind)
            return wait_us / 1000 / WORKERS / r["trace_s"] / r["worker_run_delay_ms_per_s"]
    raise SystemExit(f"no histogram in {name}")


def main():
    rows = [json.loads(line) for line in (RESULTS / "runs.jsonl").read_text().splitlines()]

    print("RPS relative to EEVDF (ratios of medians)")
    print("hogs scheduler  RPS   running time  requests per s run  max running share")
    for hogs in (12, 24):
        base = None
        for sched in ("eevdf", "bpfland", "lavd", "scx_eevdf"):
            runs = [r for r in rows if r["kind"] == "sweep" and not r["warmup"]
                    and (r["sched"], r["hogs"]) == (sched, hogs)]
            vals = (median(r["rps_avg"] for r in runs), median(map(running_share, runs)),
                    median(r["rps_avg"] / WORKERS / running_share(r) for r in runs))
            base = base or vals
            rps, run, eff = (v / b for v, b in zip(vals, base))
            print(f"{hogs:4} {sched:9} {rps:5.2f} {run:13.2f} {eff:19.2f} {vals[1]:18.0%}")

    print("\nShare of run_delay that follows a recorded wakeup, at most (median of the traced runs)")
    for hogs in (12, 24):
        for sched in ("eevdf", "bpfland", "lavd"):
            for sleep in (100, 0):
                runs = [r for r in rows if r["kind"] == "trace"
                        and (r["sched"], r["hogs"], r["sleep"]) == (sched, hogs, sleep)]
                print(f"{hogs:4} {sched:9} sleep {sleep:3} us {median(map(wakeup_wait_share, runs)):6.1%}")


if __name__ == "__main__":
    main()
