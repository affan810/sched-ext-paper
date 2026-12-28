# Publication plan

**Target:** LTB 2027 short paper (max 5 pages, ACM format). Abstract 19 January 2027 (optional), paper **1 February 2027**, AoE. Details: https://ltb2027.github.io/

**Machine:** Ryzen 5 5600X only. About two nights of machine time.

**Claim of the paper:** on a saturated 5600X, `lavd` and `bpfland` raise schbench throughput over EEVDF, and schbench's wake p99 alone is a poor way to rank them, because it covers only one of the two worker wakeups in each request.

## Experiments

### 1. Interleaved main sweep (required, one night, roughly 5-6 hours)

This removes the biggest weakness: schedulers were tested in separate batches, and `lavd` and `scx_eevdf` had 5 repeats instead of 10.

EEVDF, bpfland, lavd and scx_eevdf at 12 and 24 hogs, 10 repeats, order shuffled inside every repeat, load gate before every run. See `rerun/README.md`.

```
cd rerun
sudo python3 run_sweep.py --out trial --repeats 1 --loads 12 --runtime 5   # about 10 minutes
sudo python3 run_sweep.py --out results
sudo chown -R "$USER" results
python3 analyze.py results
```

Done when it prints "Sweep complete". Report the results whichever way they come out.

### 2. Test the wake p99 explanation (required, roughly 2.5 hours)

schbench sleeps 100 us in every request, and the wakeup from that sleep is not part of its wake p99. `-s 0` turns the sleep off. Trace each scheduler with and without it, 3 repeats.

Set `kernel.sched_schedstats=1` and stop any running scx scheduler first. Use this repo's copy of the script, because older copies ignore `SCHBENCH_EXTRA`:

```
cd scripts/desktop5600x
mkdir -p /tmp/opencode
for rep in 1 2 3; do
  for c in $(printf '%s\n' {eevdf,bpfland,lavd}:{12,24}:{100,0} | shuf); do
    IFS=: read -r s h us <<< "$c"
    SCHBENCH_EXTRA="-s $us" ./run_tid_trace.sh "split_${s}_h${h}_s${us}_r${rep}" "$s" "$h"
  done
done
```

Run this in bash. Parse each label with `parse_tid_trace.py`. The script uses the original paths on the 5600X: it reads helpers from `~/Documents/p20/scripts_5600x` and writes to `~/Documents/p20/results_5600x`. Copy the new `*split_*` files into `data/desktop5600x` afterwards.

**Sending results back:** follow "Sending the results back" in `rerun/README.md` after each experiment.

- **Supports the explanation:** with `-s 0`, traced wakeups fall to about one per request, and lavd's share of wakeups over 500 us drops sharply.
- **Does not support it:** the share stays near 23-25%. Then the paper reports the mismatch without this explanation.

`-s 0` also changes the workload, so compare shares and wakeups per request, not throughput.

### Not doing

No new NPB, GPU, energy, fairness, p2dq or rusty runs, no other machines, no extra scheduler flags. None of them is needed for the claim above.

## Corrections to this repo

- **NPB on the 5600X:** `--bind-to core` gave 21605 Mop/s, not 14406 (`d5600x_eevdf_npb4_bind.txt`). Placement does matter there, so the 3600's 4-rank loss cannot be put down to CCX topology alone.
- **24-task fairness:** `fairness_recompute.py` adds run_delay to CPU time, so its index is always 1.0. With CPU time only it is about 0.958 (EEVDF) and 0.954 (rusty).
- **Traced runs:** some schbench values in the cross-check table were read from 10-second interim output. Use the final 30-second block.

## Paper changes

1. Put the new sweep in the main table and figure, and recheck every claim against it.
2. Rewrite the wake p99 section around experiment 2. schbench's README documents the sleeps, so present this as how to read the metric, not as a bug.
3. Keep p2dq with fio as one short paragraph. Keep NPB to two or three sentences, and cut it first if space runs out.
4. Drop the GPU and energy results. Keep one sentence on rusty's migrations.
5. Convert to ACM format, within 5 pages including references unless LTB says otherwise.
6. Keep the AI-use disclosure accurate, covering code, analysis and text.

## Dates

| By | What |
|---|---|
| 2 Jan | Trial run works on the 5600X |
| 5 Jan | Both experiments finished, raw results pushed |
| 10 Jan | Paper updated with the new results |
| 18 Jan | Each author has checked a section against the raw logs and can explain it |
| 19 Jan | Abstract submitted (optional) |
| 25 Jan | All co-authors approve the final text and the venue |
| 30 Jan | Submitted, two days early |

**If time runs out:** experiment 1 matters most. Without experiment 2, the wake p99 explanation stays labelled as untested. Without experiment 1, say clearly that this is an exploratory study.

Before submitting, check LTB's registration cost, publication fee and in-person attendance rules.
