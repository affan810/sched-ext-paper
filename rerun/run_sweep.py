#!/usr/bin/env python3
"""Interleaved, randomized schbench sweep: EEVDF, bpfland, lavd, scx_eevdf.

  python3 run_sweep.py --out results --dry-run    print the schedule only
  sudo python3 run_sweep.py --out results --check  verify the machine only
  sudo python3 run_sweep.py --out results          run; same command resumes
"""
import argparse, json, os, platform, random, re, shutil, signal, subprocess, sys, time
from pathlib import Path

SYS = Path(os.environ.get("SWEEP_SYSROOT", "/"))  # overridden only by the self-test
SCX = SYS / "sys/kernel/sched_ext"
SCHEDULERS = {"eevdf": None, "bpfland": "scx_bpfland", "lavd": "scx_lavd", "scx_eevdf": "scx_eevdf"}


def text(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def make_schedule(scheds, loads, repeats, seed):
    rng = random.Random(seed)
    cells = [(s, h) for s in scheds for h in loads]
    plan = []
    for rep in range(repeats + 1):
        block = cells[:]
        rng.shuffle(block)
        plan += [{"repeat": rep, "warmup": rep == 0, "sched": s, "hogs": h} for s, h in block]
    for i, cell in enumerate(plan):
        cell["order"] = i
    return plan


def parse_schbench(out):
    """The last block of each kind is the full-run summary; earlier ones are interim."""
    res = {}
    for label, key in (("Wakeup Latencies", "wake"), ("Request Latencies", "req"), ("RPS", "rps")):
        blocks = re.findall(rf"^{label} percentiles.*\n((?:[ \t]+.*th:.*\n)+)", out, re.M)
        if blocks:
            for pct, val in re.findall(r"([\d.]+)th:\s+(\d+)", blocks[-1]):
                res[f"{key}_p{pct.removesuffix('.0')}"] = int(val)
    m = re.findall(r"^average rps:\s*([\d.]+)", out, re.M)
    if m:
        res["rps_avg"] = float(m[-1])
    missing = {"wake_p99", "req_p99", "rps_avg"} - res.keys()
    if missing:
        raise RuntimeError(f"schbench output lacks {sorted(missing)}")
    return res


def parse_stress(out):
    m = re.search(r"\]\s+cpu\s+(\d+)\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+([\d.]+)", out)
    if not m:
        raise RuntimeError("stress-ng output lacks cpu metrics")
    return float(m.group(2))


def scx_state():
    return text(SCX / "state"), text(SCX / "root/ops") or ""


def wait_for(cond, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def stop(proc, sig=signal.SIGINT):
    if proc and proc.poll() is None:
        proc.send_signal(sig)
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def load_gate(limit, timeout):
    start = time.monotonic()
    while True:
        load = float(text(SYS / "proc/loadavg").split()[0])
        if load < limit:
            return load, time.monotonic() - start
        if time.monotonic() - start > timeout:
            raise RuntimeError(f"load {load} did not fall below {limit} in {timeout}s; close other programs")
        time.sleep(2)


def worker_delay(pid, seen):
    """Record cumulative run_delay (ns) for each schbench worker thread."""
    try:
        tasks = list((SYS / f"proc/{pid}/task").iterdir())
    except OSError:
        return
    for task in tasks:
        if text(task / "comm") == "schbench-worker":
            fields = (text(task / "schedstat") or "").split()
            if len(fields) >= 2:
                seen.setdefault(task.name, []).append((time.monotonic(), int(fields[1])))


def run_cell(cell, a, out):
    name = f"{cell['order']:03d}_{cell['sched']}_{cell['hogs']}h_r{cell['repeat']}"
    row = dict(cell, name=name)
    row["load_before"], row["gate_wait_s"] = load_gate(a.load_limit, a.gate_timeout)
    sched = hogs = bench = None
    logs = out / "logs"
    with open(logs / f"{name}.sched.log", "w") as slog, open(logs / f"{name}.stress.log", "w+") as hlog, \
            open(logs / f"{name}.schbench.log", "w+") as blog:
        try:
            binary = SCHEDULERS[cell["sched"]]
            if binary:
                sched = subprocess.Popen([binary], stdout=slog, stderr=subprocess.STDOUT)
                if not wait_for(lambda: scx_state()[0] == "enabled", 20):
                    raise RuntimeError(f"{binary} did not attach; see {name}.sched.log")
            before = scx_state()
            if not binary and before[0] != "disabled":
                raise RuntimeError("sched_ext active during an EEVDF run")
            row["scx_ops"] = before[1]
            row["started"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            hogs = subprocess.Popen(["stress-ng", "--cpu", str(cell["hogs"]), "--timeout",
                                     f"{a.runtime + a.settle + 5}s", "--metrics"], stdout=hlog, stderr=subprocess.STDOUT, cwd=logs)
            time.sleep(a.settle)
            bench = subprocess.Popen(["schbench", "-m", "1", "-t", "2", "-r", str(a.runtime)],
                                     stdout=blog, stderr=subprocess.STDOUT)
            seen, deadline = {}, time.monotonic() + a.runtime + 60
            while bench.poll() is None:
                if time.monotonic() > deadline:
                    raise RuntimeError("schbench did not finish")
                worker_delay(bench.pid, seen)
                time.sleep(0.2)
            hogs.wait(60)
            if bench.returncode or hogs.returncode:
                raise RuntimeError(f"exit codes: schbench {bench.returncode}, stress-ng {hogs.returncode}")
            if scx_state() != before or (sched and sched.poll() is not None):
                raise RuntimeError("scheduler changed or was ejected during the run")
        finally:
            stop(bench)
            stop(hogs)
            stop(sched)
            if sched:
                wait_for(lambda: scx_state()[0] == "disabled", 20)
        for f in (hlog, blog):
            f.flush()
            f.seek(0)
        row.update(parse_schbench(blog.read()))
        row["hog_bogo_ops_s"] = parse_stress(hlog.read())
    rates = [(s[-1][1] - s[0][1]) / 1e6 / (s[-1][0] - s[0][0]) for s in seen.values() if len(s) > 1]
    if rates:
        row["worker_run_delay_ms_per_s"] = sum(rates) / len(rates)
    return row


def preflight(a):
    bad = []
    if platform.system() != "Linux" and SYS == Path("/"):
        sys.exit("This must run on the Linux test machine (Ryzen 5 5600X).")
    if SYS == Path("/") and os.geteuid() != 0:
        bad.append("run with sudo: loading a sched_ext scheduler needs root")
    for tool in ["schbench", "stress-ng"] + [SCHEDULERS[s] for s in a.scheds if SCHEDULERS[s]]:
        if not shutil.which(tool):
            bad.append(f"{tool} not found in PATH (sudo may use a different PATH)")
    state = scx_state()[0]
    if state != "disabled":
        bad.append(f"sched_ext state is {state!r}, expected 'disabled'; stop any scx service first")
    govs = {text(p) for p in (SYS / "sys/devices/system/cpu").glob("cpu*/cpufreq/scaling_governor")}
    if govs != {"performance"}:
        bad.append(f"CPU governor is {govs or 'unknown'}, expected performance on every CPU")
    return bad, govs


def version(cmd):
    try:
        r = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=10)
        return (r.stdout + r.stderr).strip()[:300]
    except (OSError, subprocess.TimeoutExpired):
        return None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--scheds", nargs="+", choices=SCHEDULERS, default=list(SCHEDULERS))
    p.add_argument("--loads", nargs="+", type=int, default=[12, 24])
    p.add_argument("--repeats", type=int, default=10)
    p.add_argument("--runtime", type=int, default=30)
    p.add_argument("--settle", type=int, default=5, help="seconds of hogs before schbench starts")
    p.add_argument("--load-limit", type=float, default=0.4, help="1-minute load average gate")
    p.add_argument("--gate-timeout", type=int, default=900)
    p.add_argument("--seed", type=int, default=20261226)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--check", action="store_true")
    a = p.parse_args()

    plan = make_schedule(a.scheds, a.loads, a.repeats, a.seed)
    if a.dry_run:
        for c in plan:
            print(f"{c['order']:3d} repeat={c['repeat']}{' (warm-up, discarded)' if c['warmup'] else ''} {c['sched']} {c['hogs']} hogs")
        return
    bad, govs = preflight(a)
    if bad:
        sys.exit("Not ready:\n  - " + "\n  - ".join(bad))
    if a.check:
        print("Machine is ready.")
        return

    (a.out / "logs").mkdir(parents=True, exist_ok=True)
    config = {k: getattr(a, k) for k in ("scheds", "loads", "repeats", "runtime", "settle", "load_limit", "seed")}
    config["kernel"] = platform.release()
    meta_path = a.out / "meta.json"
    if meta_path.exists():
        if json.loads(meta_path.read_text())["config"] != config:
            sys.exit("Settings or kernel differ from the existing results; use a new --out directory.")
    else:
        cpu = re.search(r"model name\s*:\s*(.*)", text(SYS / "proc/cpuinfo") or "")
        meta_path.write_text(json.dumps({
            "config": config, "cpu": cpu and cpu.group(1), "governor": sorted(govs), "schedule": plan,
            "versions": {t: version(t) for t in ["stress-ng"] + [SCHEDULERS[s] for s in a.scheds if SCHEDULERS[s]]},
        }, indent=1))
    runs = a.out / "runs.jsonl"
    done = {json.loads(l)["order"] for l in runs.read_text().splitlines()} if runs.exists() else set()
    failed = 0
    for cell in plan:
        if cell["order"] in done:
            continue
        print(f"[{cell['order'] + 1}/{len(plan)}] {cell['sched']} {cell['hogs']} hogs, repeat {cell['repeat']}", flush=True)
        try:
            row = run_cell(cell, a, a.out)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            failed += 1
            print(f"  FAILED: {e}", flush=True)
            with open(a.out / "failures.jsonl", "a") as f:
                f.write(json.dumps(dict(cell, error=str(e), time=time.strftime("%FT%T%z"))) + "\n")
            if scx_state()[0] != "disabled":
                sys.exit("A scheduler is still loaded; stopping.")
            continue
        with open(runs, "a") as f:
            f.write(json.dumps(row) + "\n")
    if failed:
        sys.exit(f"{failed} run(s) failed. The same command retries only those; report the retries in the paper.")
    print("Sweep complete. Next: python3 analyze.py", a.out)


if __name__ == "__main__":
    main()
