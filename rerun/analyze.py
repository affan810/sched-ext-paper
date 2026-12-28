#!/usr/bin/env python3
"""Statistics for the experiment results. Used by: experiment.py verify"""
import random
from collections import Counter, defaultdict
from math import comb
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


def summarize(sweep, trace, cfg):
    """Return (markdown, LaTeX main table) from lists of run dicts."""
    data, order = defaultdict(list), defaultdict(list)
    for r in sweep:
        if r["repeat"] > 0:
            for m in METRICS:
                if m in r:
                    data[r["sched"], r["hogs"], m].append(r[m])
                    order[r["sched"], r["hogs"], m].append(r["order"])
    cells = [(h, s) for h in cfg["loads"] for s in cfg["scheds"] if data[s, h, "wake_p99"]]
    f = lambda x: f"{x:.0f}" if x >= 100 else f"{x:.1f}"
    head = lambda *c: ["| " + " | ".join(c) + " |", "|" + "---|" * len(c)]
    md = ["## Medians (range)", ""] + head("Hogs", "Scheduler", "Runs", *METRICS.values())
    for h, s in cells:
        v = [data[s, h, m] for m in METRICS]
        md.append(f"| {h} | {s} | {len(v[0])} | " + " | ".join(
            f"{f(median(c))} ({f(min(c))}-{f(max(c))})" if c else "n/a" for c in v) + " |")

    comps = []
    for h, s in cells:
        for m in METRICS:
            a, b = data[s, h, m], data["eevdf", h, m]
            if s != "eevdf" and a and b:
                comps.append((h, m, s, a, b, mann_whitney(a, b)))
    rng = random.Random(cfg["seed"])
    md += ["", "## Versus EEVDF", "", "Ratio of medians. Exact Mann-Whitney p; Holm corrects across all rows.", ""]
    md += head("Hogs", "Metric", "Scheduler", "Ratio", "95% bootstrap CI", "Cliff's delta", "p", "Holm p")
    for (h, m, s, a, b, p), q in zip(comps, holm([c[5] for c in comps])):
        ratio = ci = "n/a"
        if min(b) > 0:
            lo, hi = ratio_ci(a, b, rng)
            ratio, ci = f"{median(a) / median(b):.3f}", f"[{lo:.3f}, {hi:.3f}]"
        md.append(f"| {h} | {METRICS[m]} | {s} | {ratio} | {ci} | {cliffs_delta(a, b):+.2f} | {p:.2e} | {q:.2e} |")

    md += ["", "## Drift check", "", "Spearman correlation of run order and value. With ten repeats, chance alone often gives up to about 0.65.", ""]
    md += head("Hogs", "Scheduler", *METRICS.values())
    for h, s in cells:
        md.append(f"| {h} | {s} | " + " | ".join(
            f"{spearman(order[s, h, m], data[s, h, m]):+.2f}" if data[s, h, m] else "n/a" for m in METRICS) + " |")

    md += ["", "## Trace", "", "Median over repeats. Message wakeups are the ones schbench's wake p99 times.", ""]
    md += head("Hogs", "Scheduler", "Sleep us", "Runs", "schbench wake p99", "Wakeups per request", "All >=500us", "Message >=500us", "Other >=500us")
    groups = defaultdict(list)
    for r in trace:
        groups[r["hogs"], r["sched"], -r["sleep"]].append(r)
    pct = lambda pairs: (lambda v: f"{median(v):.2f}%" if v else "n/a")([100 * a / n for a, n in pairs if n])
    for (h, s, z), rs in sorted(groups.items()):
        md.append(f"| {h:.0f} | {s} | {-z:.0f} | {len(rs)} | {median(r['wake_p99'] for r in rs):.0f} | "
                  f"{median((r['msg_n'] + r['other_n']) / (r['rps_avg'] * r['trace_s']) for r in rs):.2f} | "
                  f"{pct([(r['msg_slow'] + r['other_slow'], r['msg_n'] + r['other_n']) for r in rs])} | "
                  f"{pct([(r['msg_slow'], r['msg_n']) for r in rs])} | {pct([(r['other_slow'], r['other_n']) for r in rs])} |")

    names = {"eevdf": "EEVDF (default)", "bpfland": "bpfland (default)", "lavd": "lavd (default)", "scx_eevdf": r"scx\_eevdf"}
    rg = lambda v: f"{median(v):.0f} ({min(v):.0f}--{max(v):.0f})"
    tex = [r"\begin{tabular}{@{}lrrrrrr@{}}", r"\toprule",
           r"Configuration & Hogs & Runs & Wake p99 & Request p99 & RPS & Hog $\Delta$\\"]
    last = None
    for h, s in cells:
        if h != last:
            tex.append(r"\midrule")
            last = h
        w, q, rps, hog = (data[s, h, m] for m in list(METRICS)[:4])
        delta = "---" if s == "eevdf" else f"${100 * (median(hog) / median(data['eevdf', h, 'hog_bogo_ops_s']) - 1):+.1f}\\%$"
        tex.append(f"{names[s]} & {h} & {len(w)} & {rg(w)} & {rg(q)} & {rg(rps)} & {delta} \\\\")
    tex += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(md) + "\n", "\n".join(tex)
