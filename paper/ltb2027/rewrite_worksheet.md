# Rewriting worksheet

Answer these from your own logs and understanding, with the draft closed. Then write each section from your answers.

**Introduction**
- Why would someone replace EEVDF on a desktop? What did you expect before measuring?
- What one sentence should a reader remember?

**Setup**
- What do schbench's message and worker threads do? What do wake p99, request p99 and RPS each measure?
- Why 12 and 24 hogs? What does the load gate prevent, and what does random order prevent?

**Main result** (use only the new sweep)
- What changed for lavd and bpfland at each load, and by how much?
- What did each gain cost the hogs?
- Did any result differ from the old sweep? Say so if it did.
- What does scx_eevdf tell you? What does SCHED_IDLE tell you?

**Wakeup cross-check**
- What does `sched_wakeup` to `sched_switch` miss that `run_delay` includes?
- Why can schbench report 17 us for lavd when about a quarter of traced worker wakeups exceed 500 us? Which part of your answer is measured, and which is a guess?

**Secondary results**
- What does p2dq deadline gain, and what does it cost?
- Which facts support the CCX explanation for NPB? What else differs between the machines?

**Threats**
- After the re-run, which threats are gone and which remain?

## Sign-off

| Item | Checked by | Raw log or source |
|---|---|---|
| Main table | | |
| Cross-check table | | |
| fio table | | |
| NPB numbers | | |
| Fairness, energy, GPU numbers | | |
| Rusty migrations (first PDF also had 4-86x and 95x) | | |
| Preemption rate: per CPU or whole system? | | |
| Every reference opened and read | | |
| Each script explained by one author to the others | | |
| AI-use disclosure updated | | |
