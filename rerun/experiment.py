#!/usr/bin/env python3
"""Unattended experiments for the paper, on the Ryzen 5 5600X. Run as a normal user.

  check             verify the machine
  start [--trial]   start in the background, or resume after an interruption
  status [--trial]  show progress
  stop [--trial]    stop cleanly; start resumes
  report [--trial]  print the block to send back
  verify FILE       check a pasted report and recompute the statistics from it
"""
import argparse, csv, fcntl, hashlib, io, json, os, platform, random, re, shutil, signal, subprocess, sys, time
from pathlib import Path

import analyze

HERE = Path(__file__).resolve().parent
SYS = Path(os.environ.get("SWEEP_SYSROOT", "/"))  # test hook
BIN = os.environ.get("SWEEP_BIN", "/usr/bin")     # test hook; sudo rules name /usr/bin
SCX = SYS / "sys/kernel/sched_ext"
SCHEDULERS = {"eevdf": None, "bpfland": "scx_bpfland", "lavd": "scx_lavd", "scx_eevdf": "scx_eevdf"}
FULL = {"scheds": list(SCHEDULERS), "loads": [12, 24], "repeats": 10, "runtime": 30, "settle": 5,
        "trace_scheds": ["eevdf", "bpfland", "lavd"], "trace_loads": [12, 24], "sleeps": [100, 0],
        "trace_repeats": 3, "load_limit": 0.4, "seed": 20261226}
TRIAL = dict(FULL, loads=[12], repeats=1, runtime=10, trace_scheds=["eevdf", "lavd"], trace_loads=[12],
             sleeps=[100], trace_repeats=1)
SWEEP_COLS = ["order", "repeat", "sched", "hogs", "wake_p50", "wake_p99", "wake_p99.9", "req_p50", "req_p99",
              "rps_avg", "hog_bogo_ops_s", "worker_run_delay_ms_per_s", "load_before"]
TRACE_COLS = ["order", "repeat", "sched", "hogs", "sleep", "wake_p99", "req_p99", "rps_avg",
              "worker_run_delay_ms_per_s", "trace_s", "msg_n", "msg_slow", "other_n", "other_slow"]
BEGIN, END = "=====BEGIN P20 REPORT=====", "=====END P20 REPORT====="


def text(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def make_schedule(c):
    rng = random.Random(c["seed"])
    plan = []
    for rep in range(c["repeats"] + 1):
        block = [{"kind": "sweep", "repeat": rep, "warmup": rep == 0, "sched": s, "hogs": h, "sleep": 100}
                 for s in c["scheds"] for h in c["loads"]]
        rng.shuffle(block)
        plan += block
    for rep in range(1, c["trace_repeats"] + 1):
        block = [{"kind": "trace", "repeat": rep, "warmup": False, "sched": s, "hogs": h, "sleep": z}
                 for s in c["trace_scheds"] for h in c["trace_loads"] for z in c["sleeps"]]
        rng.shuffle(block)
        plan += block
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
                res[f"{key}_p{pct[:-2] if pct.endswith('.0') else pct}"] = int(val)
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


TRACE_PROGRAM = """BEGIN { @t0 = nsecs; }
tracepoint:sched:sched_waking /args->pid == %(w0)d || args->pid == %(w1)d/
{ @ts[args->pid] = nsecs; @kind[args->pid] = tid == %(msg)d ? 1 : 2; }
tracepoint:sched:sched_switch /(args->prev_pid == %(w0)d || args->prev_pid == %(w1)d) && (args->prev_state & 15) == 0/
{ delete(@ts[args->prev_pid]); }
tracepoint:sched:sched_switch /(args->next_pid == %(w0)d || args->next_pid == %(w1)d) && @ts[args->next_pid]/
{
  $us = (nsecs - @ts[args->next_pid]) / 1000;
  $k = @kind[args->next_pid];
  @n[$k] = count();
  if ($us >= 500) { @slow[$k] = count(); }
  @us[$k] = hist($us);
  delete(@ts[args->next_pid]);
}
interval:s:%(secs)d { exit(); }
END { @dur = nsecs - @t0; clear(@ts); clear(@kind); clear(@t0); }
"""


def parse_trace(out):
    maps = {}
    for line in out.splitlines():
        if line.startswith("{"):
            rec = json.loads(line)
            if rec.get("type") in ("map", "stats"):
                maps.update(rec["data"])
    if "@dur" not in maps or not maps.get("@n"):
        raise RuntimeError("bpftrace recorded no worker wakeups")
    n, slow = maps["@n"], maps.get("@slow", {})
    return {"trace_s": round(maps["@dur"] / 1e9, 2), "msg_n": n.get("1", 0), "msg_slow": slow.get("1", 0),
            "other_n": n.get("2", 0), "other_slow": slow.get("2", 0)}


def scx_state():
    return text(SCX / "state"), text(SCX / "root/ops") or ""


def wait_for(cond, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def stop_child(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def stop_scheduler(binary):
    subprocess.run(["sudo", "-n", f"{BIN}/pkill", "-x", binary], capture_output=True)
    if not wait_for(lambda: scx_state()[0] == "disabled", 20):
        raise SystemExit(f"{binary} is still loaded. Stop it by hand, then run start again.")


def load_gate(limit, timeout=900):
    start = time.monotonic()
    while True:
        load = float(text(SYS / "proc/loadavg").split()[0])
        if load <= limit:
            return load
        if time.monotonic() - start > timeout:
            raise RuntimeError(f"load {load} did not fall to {limit} in {timeout}s; something else is running")
        time.sleep(2)


def schbench_threads(pid):
    """Return (message tids, worker tids) for schbench -m 1 -t 2.

    schbench before f464cd1 (2025) does not name its threads. Every version creates them
    in the order main, message, worker, worker.
    """
    found = []
    for task in (SYS / f"proc/{pid}/task").glob("*"):
        stat = text(task / "stat")
        if stat:
            started = int(stat.rsplit(")", 1)[1].split()[19])
            found.append((started, int(task.name), text(task / "comm")))
    found.sort()
    msg = [t for _, t, name in found if name == "schbench-msg"]
    workers = [t for _, t, name in found if name == "schbench-worker"]
    if len(found) == 4 and not msg and not workers:
        tids = [t for _, t, _ in found]
        return tids[1:2], tids[2:]
    return msg, workers


def sample_delay(pid, tids, seen):
    for t in tids:
        fields = (text(SYS / f"proc/{pid}/task/{t}/schedstat") or "").split()
        if len(fields) >= 2:
            seen.setdefault(t, []).append((time.monotonic(), int(fields[1])))


def run_cell(cell, c, out):
    logs = out / "logs"
    name = f"{cell['order']:03d}_{cell['kind']}_{cell['sched']}_{cell['hogs']}h_s{cell['sleep']}_r{cell['repeat']}"
    row = dict(cell, load_before=load_gate(c["load_limit"]))
    binary = SCHEDULERS[cell["sched"]]
    sched = hogs = bench = tracer = None
    with open(logs / f"{name}.sched.log", "w") as slog, open(logs / f"{name}.stress.log", "w+") as hlog, \
            open(logs / f"{name}.schbench.log", "w+") as blog, open(logs / f"{name}.trace.json", "w+") as tlog:
        try:
            if scx_state()[0] != "disabled":
                raise RuntimeError("another sched_ext scheduler is loaded")
            if binary:
                sched = subprocess.Popen(["sudo", "-n", f"{BIN}/{binary}", "--stats", "5"], stdin=subprocess.DEVNULL,
                                         stdout=slog, stderr=subprocess.STDOUT)
                want = binary.removeprefix("scx_")
                if not wait_for(lambda: scx_state()[0] == "enabled" and scx_state()[1].startswith(want), 20):
                    raise RuntimeError(f"{binary} did not attach; see logs/{name}.sched.log")
            before = scx_state()
            row["scx_ops"], row["started"] = before[1], time.strftime("%Y-%m-%dT%H:%M:%S")
            hogs = subprocess.Popen(["stress-ng", "--cpu", str(cell["hogs"]), "--timeout",
                                     f"{c['runtime'] + c['settle'] + 5}s", "--metrics-brief"],
                                    stdout=hlog, stderr=subprocess.STDOUT, cwd=logs)
            time.sleep(c["settle"])
            cmd = ["schbench", "-m", "1", "-t", "2", "-r", str(c["runtime"])]
            bench = subprocess.Popen(cmd + (["-s", str(cell["sleep"])] if cell["kind"] == "trace" else []),
                                     stdout=blog, stderr=subprocess.STDOUT)
            if not wait_for(lambda: [len(t) for t in schbench_threads(bench.pid)] == [1, 2], 5):
                raise RuntimeError("could not find schbench's two worker threads")
            msg, workers = schbench_threads(bench.pid)
            if cell["kind"] == "trace":
                prog = logs / f"{name}.bt"
                prog.write_text(TRACE_PROGRAM % {"w0": workers[0], "w1": workers[1], "msg": msg[0],
                                                 "secs": c["runtime"] - 6})
                tracer = subprocess.Popen(["sudo", "-n", f"{BIN}/bpftrace", "-f", "json", str(prog)],
                                          stdin=subprocess.DEVNULL, stdout=tlog, stderr=slog)
            seen, deadline = {}, time.monotonic() + c["runtime"] + 60
            while bench.poll() is None:
                if time.monotonic() > deadline:
                    raise RuntimeError("schbench did not finish")
                sample_delay(bench.pid, workers, seen)
                time.sleep(0.2)
            if tracer and tracer.wait(30):
                raise RuntimeError(f"bpftrace failed; see logs/{name}.sched.log")
            hogs.wait(60)
            if bench.returncode or hogs.returncode:
                raise RuntimeError(f"exit codes: schbench {bench.returncode}, stress-ng {hogs.returncode}")
            if scx_state() != before or (sched and sched.poll() is not None):
                raise RuntimeError("scheduler changed or was ejected during the run")
        finally:
            stop_child(bench)
            stop_child(hogs)
            if sched:
                stop_scheduler(binary)
        for f in (hlog, blog, tlog):
            f.flush()
            f.seek(0)
        row.update(parse_schbench(blog.read()))
        row["hog_bogo_ops_s"] = parse_stress(hlog.read())
        if tracer:
            row.update(parse_trace(tlog.read()))
    rates = [(s[-1][1] - s[0][1]) / 1e6 / (s[-1][0] - s[0][0]) for s in seen.values() if len(s) > 1]
    if rates:
        row["worker_run_delay_ms_per_s"] = round(sum(rates) / len(rates), 2)
    return row


def sudo_allows(*cmd):
    r = subprocess.run(["sudo", "-n", *cmd], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return "sudo:" not in r.stderr


def version(*cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
        lines = (r.stdout + r.stderr).strip().splitlines()
        return lines[0][:80] if lines else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def cpu_model():
    m = re.search(r"model name\s*:\s*(.*)", text(SYS / "proc/cpuinfo") or "")
    return m.group(1) if m else "unknown"


def preflight():
    """Return (problems, warnings)."""
    if platform.system() != "Linux" and SYS == Path("/"):
        return ["this is not Linux; run it on the Ryzen 5 5600X"], []
    bad, warn = [], []
    if "5600X" not in cpu_model():
        bad.append(f"CPU is {cpu_model()!r}; the experiment is only valid on the Ryzen 5 5600X")
    if os.geteuid() == 0 and SYS == Path("/"):
        bad.append("run as your normal user, not with sudo")
    scx = [b for b in SCHEDULERS.values() if b]
    missing = [t for t in ["schbench", "stress-ng", "sudo"] if not shutil.which(t)]
    missing += [b for b in scx + ["bpftrace", "pkill"] if not Path(BIN, b).exists()]
    if missing:
        bad.append("not installed: " + ", ".join(missing))
    else:
        denied = [b for b in scx + ["bpftrace"] if not sudo_allows(f"{BIN}/{b}", "--version")]
        if not sudo_allows(f"{BIN}/pkill", "-x", "scx_lavd_none"):
            denied.append("pkill -x scx_*")
        if denied:
            bad.append("sudo needs a password for: " + ", ".join(denied) + " (see AGENTS.md, 'If check fails')")
    state = scx_state()[0]
    if state != "disabled":
        bad.append(f"sched_ext is {state or 'not available in this kernel'}; expected 'disabled'. "
                   "Stop the running scx scheduler or scx service")
    govs = {text(p) for p in (SYS / "sys/devices/system/cpu").glob("cpu*/cpufreq/scaling_governor")}
    if govs != {"performance"}:
        bad.append(f"CPU governor is {', '.join(sorted(map(str, govs))) or 'unknown'}; "
                   "run: sudo cpupower frequency-set -g performance")
    busy = subprocess.run(["pgrep", "-lx", "schbench|stress-ng|stress-ng-cpu|fio|sysbench"], capture_output=True, text=True)
    if busy.stdout.strip():
        bad.append("benchmarks already running: " + busy.stdout.strip().replace("\n", ", "))
    if platform.release() != "7.3.9-1-cachyos":
        warn.append(f"kernel is {platform.release()}, the earlier data used 7.3.9-1-cachyos. This is fine; it is recorded")
    return bad, warn


def rows_in(path):
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


def locked(out):
    out.mkdir(parents=True, exist_ok=True)
    f = open(out / "lock", "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        return None


def run_all(c, out):
    held = []
    if not wait_for(lambda: held.append(locked(out)) or held[-1], 5):
        sys.exit("Already running.")
    (out / "pid").write_text(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("Stopped on request."))
    (out / "logs").mkdir(exist_ok=True)
    plan, streak = make_schedule(c), 0
    for attempt in (1, 2):
        done = {r["order"] for r in rows_in(out / "runs.jsonl")}
        for cell in plan:
            if cell["order"] in done:
                continue
            print(time.strftime("%F %T"), f"run {cell['order'] + 1}/{len(plan)}", cell["kind"], cell["sched"],
                  cell["hogs"], "hogs", f"sleep {cell['sleep']}", f"repeat {cell['repeat']}", flush=True)
            try:
                row = run_cell(cell, c, out)
            except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as e:
                print("  FAILED:", e, flush=True)
                with open(out / "failures.jsonl", "a") as f:
                    f.write(json.dumps(dict(cell, error=str(e), time=time.strftime("%F %T"))) + "\n")
                streak += 1
                if streak == 3:
                    sys.exit("Stopped after three failures in a row.")
                continue
            streak = 0
            with open(out / "runs.jsonl", "a") as f:
                f.write(json.dumps(row) + "\n")
    print("Finished.", flush=True)


def start(c, out):
    lock = locked(out)
    if not lock:
        sys.exit("Already running. Use: status")
    bad, warn = preflight()
    for w in warn:
        print("Note:", w)
    if bad:
        sys.exit("NOT READY:\n  - " + "\n  - ".join(bad))
    info = {"config": c, "kernel": platform.release(), "cpu": cpu_model(),
            "schbench_sha": hashlib.sha256(Path(shutil.which("schbench")).read_bytes()).hexdigest()[:12],
            "autogroup": text(SYS / "proc/sys/kernel/sched_autogroup_enabled"),
            "ananicy": subprocess.run(["pgrep", "-x", "ananicy-cpp"], capture_output=True).returncode == 0,
            "versions": [version("stress-ng", "--version")] +
                        [version("sudo", "-n", f"{BIN}/{b}", "--version") for b in list(SCHEDULERS.values()) + ["bpftrace"] if b]}
    meta = out / "meta.json"
    if meta.exists() and rows_in(out / "runs.jsonl"):
        old = json.loads(meta.read_text())
        diff = [k for k in info if old.get(k) != info[k]]
        if diff:
            sys.exit(f"The machine or settings changed since this run began ({', '.join(diff)}). "
                     f"Rename {out} to keep it, then start again.")
    meta.write_text(json.dumps(info, indent=1))
    cmd = [sys.executable, "-u", str(HERE / "experiment.py"), "_run"] + (["--trial"] if c is TRIAL else [])
    inhibit = ["systemd-inhibit", "--what=idle:sleep", "--why=P20 benchmark"]
    if shutil.which(inhibit[0]) and subprocess.run(inhibit + ["true"], capture_output=True).returncode == 0:
        cmd = inhibit + cmd
    else:
        print("Note: could not block automatic sleep. Make sure the machine will not suspend.")
    lock.close()
    with open(out / "run.log", "a") as log:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(3)
    status(c, out)


def progress(c, out):
    lock = locked(out)
    if lock:
        lock.close()
    return lock is None, rows_in(out / "runs.jsonl"), rows_in(out / "failures.jsonl"), len(make_schedule(c))


def status(c, out):
    running, rows, fails, total = progress(c, out)
    state = "COMPLETE" if len(rows) == total else "RUNNING" if running else "NOT RUNNING"
    print(f"{state}: {len(rows)}/{total} runs done, {len(fails)} failed attempts")
    if state == "RUNNING":
        if len(rows) >= 3:
            t = [time.mktime(time.strptime(r["started"], "%Y-%m-%dT%H:%M:%S")) for r in rows[-10:]]
            print(f"About {(t[-1] - t[0]) / (len(t) - 1) * (total - len(rows)) / 3600:.1f} hours left")
        print("Nothing to do. Check again later; checking often disturbs the measurements.")
    elif state == "COMPLETE":
        print("Next: report")
    else:
        print("Next: read the last lines below, fix the cause, then run start to resume")
    for line in (text(out / "run.log") or "").splitlines()[-4:]:
        print("  |", line)


def digest(lines):
    """Ignore whitespace, which terminals change when text is copied."""
    return hashlib.sha256("".join("".join(lines).split()).encode()).hexdigest()[:16]


def table(cols, rows):
    """CSV without a header, to keep every line short; the columns are the *_COLS lists."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for r in rows:
        w.writerow([("" if r.get(k) is None else f"{r[k]:g}" if isinstance(r[k], float) and r[k] < 1e5 else r[k]) for k in cols])
    return buf.getvalue().splitlines()


def report(c, out):
    running, rows, fails, total = progress(c, out)
    if not rows:
        sys.exit("No results yet.")
    meta = json.loads((out / "meta.json").read_text())
    rows.sort(key=lambda r: r["order"])
    body = [f"status,{'complete' if len(rows) == total else 'INCOMPLETE'},{len(rows)},{total},trial={c is TRIAL}",
            *(f"{k},{meta[k]}" for k in ("cpu", "kernel", "schbench_sha", "autogroup", "ananicy")),
            *(f"version,{v}" for v in meta["versions"]),
            f"time,{min(r['started'] for r in rows)},{max(r['started'] for r in rows)}",
            "ops," + ";".join(sorted({r["scx_ops"] for r in rows if r["scx_ops"]}))]
    body += [f"failure,{f['order']},{f['sched']},{f['hogs']},{f['time']},{f['error'][:50]}" for f in fails]
    body += ["#sweep"] + table(SWEEP_COLS, [r for r in rows if r["kind"] == "sweep"])
    body += ["#trace"] + table(TRACE_COLS, [r for r in rows if r["kind"] == "trace"])
    block = "\n".join([BEGIN] + body + [f"checksum,{digest(body)}", END])
    (out / "REPORT.txt").write_text(block + "\n")
    print(block)


def verify(path):
    """Accept a report surrounded by other text, as pasted from a terminal."""
    raw = Path(path).read_text()
    if BEGIN not in raw or END not in raw:
        sys.exit("INCOMPLETE PASTE: the BEGIN or END line is missing.")
    lines = [l.strip() for l in raw.split(BEGIN)[-1].split(END)[0].splitlines() if l.strip()]
    given = lines.pop().removeprefix("checksum,")
    if given != digest(lines):
        sys.exit(f"CHECKSUM MISMATCH: the text was changed or cut (expected {given}, got {digest(lines)}).")
    i, j = lines.index("#sweep"), lines.index("#trace")
    num = lambda v: None if v == "" else float(v) if re.fullmatch(r"-?[\d.]+(e[+-]?\d+)?", v) else v
    read = lambda part, cols: [{k: num(v) for k, v in r.items() if v != ""} for r in csv.DictReader(part, cols)]
    print("Checksum OK:", lines[0])
    print("\n".join(l for l in lines[:i] if l.startswith("failure")))
    md, tex = analyze.summarize(read(lines[i + 1:j], SWEEP_COLS), read(lines[j + 1:], TRACE_COLS),
                                TRIAL if lines[0].endswith("trial=True") else FULL)
    print(md, tex, sep="\n")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["check", "start", "status", "stop", "report", "verify", "_run"])
    p.add_argument("file", nargs="?")
    p.add_argument("--trial", action="store_true")
    a = p.parse_args()
    c, out = (TRIAL, HERE / "trial") if a.trial else (FULL, HERE / "results")
    if a.command == "check":
        bad, warn = preflight()
        for w in warn:
            print("Note:", w)
        if bad:
            sys.exit("NOT READY:\n  - " + "\n  - ".join(bad))
        print("READY")
    elif a.command == "verify":
        verify(a.file or p.error("verify needs a file"))
    elif a.command == "stop":
        if progress(c, out)[0]:
            os.kill(int(text(out / "pid")), signal.SIGTERM)
            wait_for(lambda: not progress(c, out)[0], 60)
        status(c, out)
    else:
        {"start": start, "status": status, "report": report, "_run": run_all}[a.command](c, out)


if __name__ == "__main__":
    main()
