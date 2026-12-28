# Instructions for the agent running the experiments

You are on the Ryzen 5 5600X desktop. Your job is to run one prepared experiment and give the user its report to copy. Everything goes through `rerun/experiment.py`. The older `scripts/` folder is history; do not run it.

## Rules

- Do not edit the scripts, settings or result files. If something is broken, stop and tell the user the exact error.
- Run as the normal user, never with `sudo`. The runner calls `sudo` itself where needed.
- Never invent, round or summarize results. The report must reach the user exactly as printed.
- Do not repeat a finished run to get different numbers.
- While it runs, leave the machine idle. No builds, browsing or other work, and check status at most once an hour.

## Steps

Run these from the main folder of this repo.

1. **Check the machine.**
   ```
   python3 rerun/experiment.py check
   ```
   Continue when it prints `READY`. Otherwise see "If check fails".

2. **Trial, about 20 minutes.** It returns at once and runs in the background.
   ```
   python3 rerun/experiment.py start --trial
   python3 rerun/experiment.py status --trial
   ```
   Wait for `COMPLETE: 10/10 runs done, 0 failed attempts`. If anything failed, stop and show the user the output of `status --trial`. After pulling a fix for the scripts, delete the old trial with `rm -rf rerun/trial` before starting it again.

3. **Full run, roughly 8 to 11 hours.** Tell the user to leave the computer on and unused, ideally overnight.
   ```
   python3 rerun/experiment.py start
   python3 rerun/experiment.py status
   ```
   It keeps running if you or the terminal close. After a crash or reboot, run `check`, then `start` again; it resumes.

4. **Report.** When status says `COMPLETE: 124/124`:
   ```
   python3 rerun/experiment.py report
   ```
   Show the user the whole block, from `=====BEGIN P20 REPORT=====` to `=====END P20 REPORT=====`, in one code block with nothing changed or left out. A checksum in it detects any change.

   The safest way to copy it is for the user to run this in their own terminal, then paste:
   ```
   python3 rerun/experiment.py report | wl-copy
   ```
   The same text is saved in `rerun/results/REPORT.txt`.

5. **Save the raw logs.** The paper needs them to be available.
   ```
   git add rerun/results
   git commit -m "Add interleaved sweep and wakeup trace results"
   git pull --rebase
   git push
   ```
   If the push fails, tell the user and keep the `rerun/results` folder.

Also tell the user about anything unusual, such as a reboot, a failed run or other programs that were active.

## If check fails

Ask the user to do these themselves, since they need a password.

| Message | What the user should do |
|---|---|
| CPU governor is ... | `sudo cpupower frequency-set -g performance` |
| sched_ext is enabled | Stop the running scheduler, for example `sudo systemctl stop scx_loader` or `sudo systemctl stop scx`, or close the terminal running it |
| sudo needs a password for ... | Restore the rules file used for the earlier experiments, `/etc/sudoers.d/p20-agent`, with `sudo visudo -f /etc/sudoers.d/p20-agent` |
| not installed: ... | Install the named program |
| benchmarks already running | Wait for them, or stop them |

The rules file needs this one line, with the right user name. It gives root access to these tools without a password, so the user may want to remove it afterwards.

```
USERNAME ALL=(root) NOPASSWD: /usr/bin/scx_*, /usr/bin/pkill -x scx_*, /usr/bin/bpftrace *
```

## If the full run stops early

`status` shows the last messages. The runner retries each failed run once and stops after three failures in a row. Fix the cause if it is on the list above, then run `start` again. Otherwise stop, run `report` anyway, and give the user both the report and the status output.
