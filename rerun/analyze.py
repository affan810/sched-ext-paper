#!/usr/bin/env python3
"""Summarize a sweep: python3 analyze.py results  ->  summary.md, table.tex"""
import json, random, sys
from collections import Counter, defaultdict
from math import comb
from pathlib import Path
from statistics import median

METRICS = {"wake_p99": "Wake p99 (us)", "req_p99": "Request p99 (us)", "rps_avg": "RPS",
           "hog_bogo_ops_s": "Hog bogo-ops/s", "worker_run_delay_ms_per_s": "Worker run_delay (ms/s)"}


def midranks(v):
    """Ranks doubled so that ties stay integral."""
    s = sorted(v)
    first = {}
    for i, x in enumerate(s):
        first.setdefault(x, i)
    n = Counter(v)
    return [2 * first[x] + n[x] + 1 for x in v]


def mann_whitney(a, b):
    """Exact two-sided permutation p-value on the rank sum, valid with ties."""
    r = midranks(a + b)
    n, total = len(a), sum(r)
    ways = [Counter() for _ in range(n + 1)]
    ways[0][0] = 1
    for x in r:
        for k in range(n, 0, -1):
            for s, c in ways[k - 1].items():
                ways[k][s + x] += c
    N = len(r)
    dev = abs(sum(r[:n]) * N - n * total)
    return sum(c for s, c in ways[n].items() if abs(s * N - n * total) >= dev) / comb(N, n)


def cliffs_delta(a, b):
    return sum((x > y) - (x < y) for x in a for y in b) / (len(a) * len(b))


def ratio_ci(a, b, rng, n=20000):
    q = sorted(median(rng.choices(a, k=len(a))) / median(rng.choices(b, k=len(b))) for _ in range(n))
    return q[int(.025 * n)], q[int(.975 * n) - 1]


def holm(ps):
    out, worst = [0.0] * len(ps), 0.0
    for rank, i in enumerate(sorted(range(len(ps)), key=ps.__getitem__)):
        worst = max(worst, min(1.0, ps[i] * (len(ps) - rank)))
        out[i] = worst
    return out


def spearman(x, y):
    rx, ry = midranks(x), midranks(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    d = (sum((i - mx) ** 2 for i in rx) * sum((j - my) ** 2 for j in ry)) ** .5
    return sum((i - mx) * (j - my) for i, j in zip(rx, ry)) / d if d else 0.0


def main(out):
    meta = json.loads((out / "meta.json").read_text())
    cfg = meta["config"]
    data, order = defaultdict(list), defaultdict(list)
    for r in map(json.loads, (out / "runs.jsonl").read_text().splitlines()):
        if not r["warmup"]:
            for m in METRICS:
                if m in r:
                    data[r["sched"], r["hogs"], m].append(r[m])
                    order[r["sched"], r["hogs"], m].append(r["order"])
    short = [f"{s} {h} hogs ({len(data[s, h, 'wake_p99'])}/{cfg['repeats']})" for s in cfg["scheds"]
             for h in cfg["loads"] if len(data[s, h, "wake_p99"]) != cfg["repeats"]]
    if short:
        sys.exit("Sweep incomplete: " + ", ".join(short))
    rng = random.Random(cfg["seed"])
    comps = []
    for h in cfg["loads"]:
        for m in METRICS:
            for s in cfg["scheds"]:
                a, b = data[s, h, m], data["eevdf", h, m]
                if s != "eevdf" and a and b:
                    comps.append((h, m, s, a, b, mann_whitney(a, b)))
    adj = holm([c[5] for c in comps])

    fails = out / "failures.jsonl"
    nfail = len(fails.read_text().splitlines()) if fails.exists() else 0
    f = lambda x: f"{x:.0f}" if x >= 100 else f"{x:.1f}"
    md = ["# Sweep summary", "", f"CPU: {meta['cpu']}. Kernel: {cfg['kernel']}. Seed: {cfg['seed']}. "
          f"{cfg['repeats']} repeats per cell, warm-ups excluded. Failed attempts: {nfail}.", "",
          "## Medians (range)", "", "| Hogs | Scheduler | " + " | ".join(METRICS.values()) + " |",
          "|" + "---|" * (len(METRICS) + 2)]
    for h in cfg["loads"]:
        for s in cfg["scheds"]:
            cells = [data[s, h, m] for m in METRICS]
            md.append(f"| {h} | {s} | " + " | ".join(f"{f(median(c))} ({f(min(c))}-{f(max(c))})" if c else "n/a" for c in cells) + " |")
    md += ["", "## Versus EEVDF", "", "The ratio is scheduler median / EEVDF median. p is exact Mann-Whitney; Holm corrects across all rows.", "",
           "| Hogs | Metric | Scheduler | Ratio | 95% bootstrap CI | Cliff's delta | p | Holm p |", "|" + "---|" * 8]
    for (h, m, s, a, b, p), q in zip(comps, adj):
        if median(b) and min(b) > 0:
            lo, hi = ratio_ci(a, b, rng)
            ratio, ci = f"{median(a) / median(b):.3f}", f"[{lo:.3f}, {hi:.3f}]"
        else:
            ratio = ci = "n/a"
        md.append(f"| {h} | {METRICS[m]} | {s} | {ratio} | {ci} | {cliffs_delta(a, b):+.2f} | {p:.2e} | {q:.2e} |")
    md += ["", "## Drift check", "", "Spearman correlation between run order and value. Values near +1 or -1 suggest drift; with ten repeats, chance alone often gives up to about 0.65.", "",
           "| Hogs | Scheduler | " + " | ".join(METRICS.values()) + " |", "|" + "---|" * (len(METRICS) + 2)]
    for h in cfg["loads"]:
        for s in cfg["scheds"]:
            md.append(f"| {h} | {s} | " + " | ".join(
                f"{spearman(order[s, h, m], data[s, h, m]):+.2f}" if data[s, h, m] else "n/a" for m in METRICS) + " |")
    (out / "summary.md").write_text("\n".join(md) + "\n")

    names = {"eevdf": "EEVDF (default)", "bpfland": "bpfland (default)", "lavd": "lavd (default)", "scx_eevdf": r"scx\_eevdf"}
    rg = lambda v: f"{median(v):.0f} ({min(v):.0f}--{max(v):.0f})"
    tex = [r"\begin{tabular}{@{}lrrrrrr@{}}", r"\toprule",
           r"Configuration & Hogs & Runs & Wake p99 & Request p99 & RPS & Hog $\Delta$\\"]
    for h in cfg["loads"]:
        tex.append(r"\midrule")
        base = median(data["eevdf", h, "hog_bogo_ops_s"]) if data["eevdf", h, "hog_bogo_ops_s"] else None
        for s in cfg["scheds"]:
            w, q, rps, hog = (data[s, h, m] for m in list(METRICS)[:4])
            delta = "---" if s == "eevdf" or not base else f"${100 * (median(hog) / base - 1):+.1f}\\%$"
            tex.append(f"{names[s]} & {h} & {len(w)} & {rg(w)} & {rg(q)} & {rg(rps)} & {delta} \\\\")
    tex += [r"\bottomrule", r"\end{tabular}"]
    (out / "table.tex").write_text("\n".join(tex) + "\n")
    print("Wrote", out / "summary.md", "and", out / "table.tex")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
