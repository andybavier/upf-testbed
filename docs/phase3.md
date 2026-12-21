# Phase 3: Tests for the #1292 refactor

Status: in progress. Runs record linerate statistics, `compare.py` compares
a branch against `main`, and the baseline on upstream `main` is done. The
other phase 3 tests are next.

Phase 3 makes the phase 2 setup useful for checking refactor branches, such
as the control-plane changes proposed in [omec-project/upf#1292], against
`main` on real hardware. Most of that work is meant not to change dataplane
behavior, and the PTF linerate tests that would catch a change only run on a
testbed like this one.

## Recording statistics

The linerate tests check loss and latency against fixed limits and print
almost nothing, so a passing run says little about how close it came. To
record the numbers, `ptf.sh` appends
[`scripts/ptf-metrics.py`](../scripts/ptf-metrics.py) to the branch's
`ptf/lib/trex_utils.py`. It wraps `get_flow_stats` and `get_latency_stats`,
which the tests call to read TRex's statistics, and writes each result, with
the test's name, to `ptf-log/testbed-metrics.jsonl` in the run's results.
The tests see the same values as before. The change is in each run's
`localization.diff`.

Runs are filed by the ref they tested:
`/var/lib/upf-testbed/results/<ref>/<timestamp>-<suite>/`, with `/` in the
ref replaced by `_`. `--label` sets another name, for example to keep two
configurations of one branch apart.

## Comparing runs

[`scripts/compare.py`](../scripts/compare.py) takes two run directories, or
two directories of runs:

```bash
python3 /local/repository/scripts/compare.py \
  /var/lib/upf-testbed/results/main /var/lib/upf-testbed/results/<branch>
```

For each test it shows how many runs passed on each side, then the loss of
each flow-stats read and the latency (average, p50, p99, p99.9, max, jitter)
of each latency read. `mbr` reads stats once per rate, so it gets a row per
read. With several runs on a side, each value is the median across them.

It flags B as a regression when:

- a test passed in every A run but not in every B run (the reverse is marked
  "fixed");
- loss changed, either way, by more than 0.1 percentage points. The MBR
  non-conforming tests expect about 50% loss, so a drop there means the
  policer stopped dropping;
- a latency figure other than max rose by more than 25% and by more than
  10 µs. Max is one packet's latency, so it is shown but not flagged.

and exits 1 if anything is flagged. `--markdown` prints the table for a PR
comment. The thresholds come from the [baseline](#baseline-on-main).

## Workflow

On the upf node, build and start the branch:

```bash
sudo /local/repository/scripts/upf.sh build --repo https://github.com/<you>/upf --ref <branch>
sudo /local/repository/scripts/upf.sh start
```

On the trex node:

```bash
sudo /local/repository/scripts/ptf.sh --upf-repo https://github.com/<you>/upf --upf-ref <branch> unary
sudo /local/repository/scripts/ptf.sh --upf-repo https://github.com/<you>/upf --upf-ref <branch> linerate
```

Run `upf.sh start` again before each linerate run: `baseline`'s tail latency
degrades as one UPF instance serves repeated runs ([omec-project/upf#1392]).
Repeat the linerate run at least three times per ref, then compare with the
same number of runs on `main`. The restart matters for the comparison too:
`compare.py` takes the median across runs, so one degraded run among three
doesn't show.

`upf.sh build` and `ptf.sh` each fetch their ref, so to test a moving branch
such as `main`, pass both the same commit and give `ptf.sh` a `--label`:

```bash
sha=$(git ls-remote https://github.com/omec-project/upf refs/heads/main | cut -f1)
sudo /local/repository/scripts/ptf.sh --upf-ref "$sha" --label main linerate
```

`ptf.sh --patch FILE` applies a patch to the checkout before the run, for
trying a change without pushing a branch; it shows up in the run's
`localization.diff`. [`patches/`](../patches) holds the ones used here.

Run `ptf.sh` and `upf.sh build` over ssh with their output sent to a file or
`/dev/null`, not piped: the session can stay open after the script finishes,
because processes it leaves running, such as the TRex daemon, can hold the
pipe. Each run's output is in its `run.log` either way.

## Baseline on `main`

Run 2026-11-08 on two c220g5 nodes at Wisconsin, X710 firmware 9.20 (phases 1
and 2 had 8.50), TRex v3.08, upstream `main` at
[`85200539b`](https://github.com/omec-project/upf/commit/85200539b73628a1049bc317223e6c8aa2bfc3db).
Both nodes built and tested that commit, not the moving `main` branch, with
`--label main` so the runs are filed under `results/main`.

Unary passed 5/5. Linerate passed 6/6 in each of three runs, each on a freshly
started UPF, in about 315 seconds a run.

| Measure | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| `baseline` loss | 0 of 1,000,000 | 0 | 0 |
| `baseline` latency avg / p50 / p99 / p99.9 | 24 / 30 / 50 / 60 µs | 25 / 30 / 50 / 60 µs | 24 / 30 / 50 / 60 µs |
| `baseline` jitter | 7 µs | 7 µs | 5 µs |
| `baseline` max | 1,324 µs | 1,421 µs | 1,953 µs |
| `baseline` packets ≥ 100 µs / ≥ 1 ms | 571 / 56 | 574 / 97 | 774 / 220 |
| MBR conforming loss, uplink and downlink, at each of 4 rates | 0% | 0% | 0% |
| MBR non-conforming loss, same | 49.7% | 49.7% | 49.7% |
| `qos_metrics` loss | 0% | 0% | 0% |

Comparing the runs in pairs, loss varied by at most 0.01 percentage points and
average, p50, p99 and p99.9 latency by at most 1 µs; the percentiles come from
TRex's histogram, whose buckets are 10 µs wide below 100 µs. Max varied by up
to 629 µs. The original thresholds flagged that as a regression of `main`
against itself, so `compare.py` no longer flags max. The 0.1-point loss
threshold is ten times the noise seen, and a percentile has to move up at
least two histogram buckets to be flagged.

The non-conforming tests send at twice each MBR, so 49.7% loss is the policer
working: the received rates come out at about the MBRs, for example 10, 50,
100 and 200 Mbps for the uplink test.

The slow tail matches phase 2's result on a fresh UPF (125 packets ≥ 1 ms,
p99.9 60 µs). It grew across the three runs even though each started a new
UPF; three runs aren't enough to say whether that is a trend or noise.

## Repeated runs on one UPF

Run 2026-11-08 on the same nodes and commit, to check whether
[omec-project/upf#1392] still happens on these nodes, which have newer NIC
firmware than phase 2's. The UPF was started once, then the linerate suite ran
three times (`results/main-noreset`). All three passed 6/6.

| Run on one UPF | `baseline` p99.9 | Packets ≥ 1 ms | Packets ≥ 100 µs | Max |
|---|---|---|---|---|
| 1 | 60 µs | 53 | 429 | 1,219 µs |
| 2 | 60 µs | 27 | 446 | 1,157 µs |
| 3 | 900 µs | 879 | 1,726 | 1,672 µs |

So it still happens, starting on the third run here rather than the second as
in phase 2 (60, 300, then 2,000 µs), and run 3 stayed just under `baseline`'s
1,000 µs limit. One or two suite runs on one UPF look clean, which may be why
other testbeds don't need the restart. The tail also varies on a fresh UPF: 53
to 220 packets ≥ 1 ms across the first runs today.

## FlowMeasure statistics and the PTF tests

Phase 2 suspected BESS's `FlowMeasure` modules for #1392. Looking into that
showed how the PTF tests read session statistics, and that it doesn't work as
intended.

Each `FlowMeasure` module counts packets into one of two tables, A or B. A
reader flips which one is active, then reads and clears the other
(`bess/core/modules/flow_measure.cc`); BESS refuses to read the active one.
`preQosFlowMeasure` is the leader and the only module that can flip; the two
followers, `postDLQosFlowMeasure` and `postULQosFlowMeasure`, learn the active
table from the packets that reach them.

- **The PFCP agent flips once at startup.** Its Prometheus collector's
  `Describe` uses `prometheus.DescribeByCollect`, so registering it runs
  `SessionStats`, which flips (`pfcpiface/telemetry.go`). The agent's log
  shows `SessionStats`'s warning a second after it starts. On a fresh UPF, B
  is active.
- **The tests never flip.** `getSessionStats()` always reads table A
  (`ptf/lib/grpc_test.py`). Every linerate test calls it through
  `@autocleanup` before it starts, to "clear QoS stats". That clears table A,
  which gets no packets; table B counts everything for as long as the UPF
  runs.
- **A metrics scrape breaks the suite.** Each scrape of the agent's
  `/metrics` flips the tables. After an odd number of scrapes, A is active,
  and every test errors on its first read with `refusing to read active
  buffer`, before sending traffic. Whether the suite can run depends on how
  many scrapes have happened since the UPF started.
- **The agent's own scrape fails when there's been no traffic.** After a
  flip, the followers keep the old table active until packets reach them, so
  a scrape on an idle UPF can't read them: the agent logged
  `postDLQosFlowMeasure read failed: refusing to read active buffer` for a
  scrape right after a run.
- **`qos_metrics` checks nothing.** It reads table A, which is empty, so its
  per-flow latency and jitter checks loop over an empty list. Only its loss
  check, which uses TRex's counters, does anything.

To test whether `FlowMeasure` state causes #1392, the suite was run three
times on one UPF with a `/metrics` scrape between runs, to clear the tables
(`results/main-scrape`). That didn't work as planned. After the first scrape,
run 2's tests all errored on the read before sending traffic, and the scrape
could only clear the leader's table, since the followers had no traffic to
learn of the flip. The second run with traffic had a p99.9 of 300 µs, 45
packets ≥ 1 ms and 1,201 ≥ 100 µs: worse than test 1's second run, not
better. The tables are keyed by session and PDR and sized at startup, and
repeated runs install the same sessions, so they don't obviously grow from
run to run either. The theory looks weaker, but a clean test needs the
upstream fixes below.

Settled on 2026-12-03 with those fixes in place: `main` degrades and the fix
doesn't ([below](#2026-12-03-1442-on-hardware)).

## `qos_metrics` with a real stats read

[`patches/qos-metrics-flip.diff`](../patches/qos-metrics-flip.diff) makes
`qos_metrics` read the way the agent does: it flips before the traffic, flips
again while traffic still flows so the followers follow, then reads and
clears the old table and prints a summary across flows. With it, on a fresh
UPF (`results/qos-flip`), the stats covered 10,000 flows and about 890,000
packets, nearly all of the 10-second run, and the test passed:

| Downlink, per flow | Median flow | Worst flow | Flows > 20 µs | Flows at 100 µs |
|---|---|---|---|---|
| Latency p90 | 6 µs | 7 µs | 0 | 0 |
| Latency p99 | 7 µs | 100 µs | 392 | 2 |
| Latency p99.9 | 7 µs | 100 µs | 447 | 2 |
| Jitter p99 | 3 µs | 100 µs | 444 | 2 |

These are latencies inside BESS, which is why they're far below TRex's
end-to-end figures. Even with real data, the checks can't fail:

- `FlowMeasure`'s histograms cover 0–100 µs in 1 µs buckets
  (`bess/core/modules/flow_measure.h`), so anything slower reads as 100 µs.
  The test's limits are p99 ≤ 100 µs, p99.9 ≤ 200 µs and jitter p99 ≤ 100 µs,
  at or above that ceiling. The two flows at the ceiling passed at exactly
  100 µs.
- At 100 kpps over 10,000 flows, each flow gets about 89 packets, so its p99
  and p99.9 are its one or two slowest packets.

So a UPF as slow as #1392's third runs would fail `baseline`, which TRex
measures, and still pass `qos_metrics`.

The summary's `above_range` columns were always zero for another reason:
`FlowMeasure`'s read never filled them in (see 2026-12-03 below).

## 2026-12-03: #1442 on hardware

On a new experiment (trex `c220g5-120127`, upf `c220g5-120126`; X710 firmware
8.50, where 2026-11-08's nodes had 9.20), with two fixes in branches:

- [omec-project/upf#1442] (`b4a0c957f`): the agent no longer reads the stats
  at startup, and PTF `getSessionStats()` flips, then reads and clears the
  retired table (fixes 2 and 4 below).
- `qos-metrics-checks` on andybavier/upf, stacked on #1442: `qos_metrics`
  reads after the traffic and checks the share of packets at or above 100 µs,
  the mean, and the 99th percentile across flows of each flow's p90 latency
  and jitter ([omec-project/upf#1443]).

The raw results are in [`results/2026-12-03`](../results/2026-12-03), one
directory per label. All 15 linerate runs passed 6/6, and unary passed 5/5.

### #1442 needs no restart, and scrapes don't break it

`pr4-noreset`: the UPF was started once, then unary and three linerate runs
followed with no restart, and a `/metrics` scrape before the third run. The
scrape read the stats (80,691 `upf_session_*` lines), so it flipped the
tables; before #1442 the next run would have errored on its first read. No
test logged `refusing to read active buffer`, and every run passed.

### #1392 and the uncleared table

Four sets of three linerate runs, each on one UPF started fresh, in this
order. `baseline`'s TRex statistics:

| Order | Branch (label) | p99.9, runs 1 / 2 / 3 | Packets ≥ 1 ms | Max |
|---|---|---|---|---|
| 1 | #1442 (`pr4-noreset`, after unary) | 60 / 60 / 60 µs | 2 / 0 / 13 | 1,006 / 979 / 1,122 µs |
| 2 | `qos-metrics-checks` (`qos-checks`) | 60 / 60 / 60 µs | 0 / 164 / 76 | 765 / 1,444 / 1,300 µs |
| 3 | `qos-metrics-checks` + BESS fix (`qos-checks-bess`) | 60 / 60 / 60 µs | 48 / 45 / 0 | 1,207 / 1,268 / 648 µs |
| 4 | **`main` `d7652e834` (`main-today`)** | 60 / **400** / **600** µs | 54 / **489** / **683** | 1,241 / 1,129 / 1,521 µs |
| 5 | #1442 again (`pr4-aba`) | 60 / 60 / 60 µs | 0 / 47 / 0 | 294 / 1,245 / 946 µs |
| 6 | `main` + BESS fix + no-clear `qos_metrics` (`qos-degraded`) | 60 / 60 / 60 µs | 34 / 71 / 14 | 1,180 / 1,356 / 1,125 µs |
| 7 | **`main` again (`main-repeat`)** | 60 / 60 / **700** µs | 40 / 31 / **746** | 1,378 / 1,173 / 1,142 µs |

`main` degrades from its second run, as on 2026-11-08 and in phase 2. With
#1442 it doesn't, in twelve runs, before and after `main`, so it isn't the
time of day or the nodes' state. What #1442 changes on this path is that
`@autocleanup`'s read now flips and clears the table the traffic is counted
in; on `main` that table is never read or cleared for as long as the UPF runs.
How an uncleared table slows the datapath isn't measured here, and set 6
argues against the simplest story. It ran `main`'s agent and PTF read, so
nothing cleared the table either, plus the BESS read fix and a `qos_metrics`
that snapshots the table without clearing it: flip, read the retired table
with `clear=False`, flip back, before and after its traffic
(`qos-degraded-experiment` on andybavier/upf, `4684b47fd`). It didn't
degrade, while `main` alone did in both of today's sets (onset at run 2 in
one, run 3 in the other, as on 2026-11-08). Its snapshots also showed the
table held only the 10,000 keys `qos_metrics` uses after three suites, so it
doesn't fill up with every test's keys. With an onset that moves between runs
2 and 3, one set that didn't degrade in three runs isn't conclusive, but it
suggests that flipping or reading the table, rather than clearing it, is
what keeps the slowdown away.

This is the PTF path, where the tests are the only reader. A deployed UPF
whose metrics are scraped flips and clears the tables on every scrape; one
with flow measurement on and nothing scraping it would build up the same
table.

The ≥ 1 ms counts and max vary on every branch (0 to 164 packets with
#1442): occasional stalls, not the run-over-run growth #1392 describes.

#1392 was closed the same day and isn't being pursued: the maintainer who
runs these tests hasn't seen it, and no one has reported UPF performance
problems. It needs repeated suites on one UPF that nothing scrapes, and even
then `baseline` passed in every run today, so what triggers it stays unknown.

### `FlowMeasure`'s read left out the histogram counts

The first `qos-checks` runs reported 10,000 flows and 0 packets. A
`FlowMeasure` read (`CommandReadStats` in `flow_measure.cc`) filled in only
the requested percentiles, `total_packets` and `total_bytes`. The response
defines each histogram's `count`, `above_range`, `min_ns`, `avg_ns`, `max_ns`
and `total_ns`, and `Summarize` computes them, but they were never set; BESS's
`Measure` module sets them all. So the share of packets beyond 100 µs and the
mean couldn't be read, and 2026-11-08's `above_range` columns were zeros.
Commit `0248454df` on `qos-metrics-checks` fills them in. With it
(`qos-checks-bess`), out of 1,000,001 packets per run:

| Run | Pre-QoS latency ≥ 100 µs | Post-QoS DL latency ≥ 100 µs | Post-QoS DL jitter ≥ 100 µs | Post-QoS DL mean | 99th-percentile flow's p90 |
|---|---|---|---|---|---|
| 1 | 0 | 65 | 129 | 5.0 µs | 7 µs |
| 2 | 200 | 237 | 397 | 5.2 µs | 7 µs |
| 3 | 0 | 1 | 0 | 4.9 µs | 7 µs |

The slow packets come in bursts and show up before QoS as well as after, so
they look like occasional stalls rather than one slow stage. At most 0.024%
of packets were at or above 100 µs, against the branch's provisional limit of
0.1%. `qos_metrics` on `main` wasn't run with these checks, and with #1392
closed there's no degraded UPF to calibrate against, so limits would come
from these healthy runs plus headroom.

## 2026-12-07: #1448 on hardware

[omec-project/upf#1448], the PR for #1443, at its head `e3f29c4ab`, on a new
experiment (trex `c220g5-120107`, upf `c220g5-120109`, Wisconsin). Raw
results are under `results/2026-12-07/`.

### Unary and linerate on one UPF

The UPF was started once. Unary passed 5/5, then linerate passed 6/6 three
times with no restart (`pr1448`). `baseline`'s p99.9 was 60 µs in every run,
the same as #1442's runs on 2026-12-03 (`compare.py` shows no change).

`qos_metrics` passed with all of the PR's checks. Post-QoS downlink, out of
1,000,001 packets per run:

| Run | Latency ≥ 100 µs | Jitter ≥ 100 µs | Mean latency | 99th-percentile flow's p90, latency / jitter |
|---|---|---|---|---|
| 1 | 197 (0.020%) | 387 (0.039%) | 4.2 µs | 6 / 2 µs |
| 2 | 244 (0.024%) | 485 (0.049%) | 4.8 µs | 7 / 2 µs |
| 3 | 99 (0.010%) | 196 (0.020%) | 5.3 µs | 7 / 2 µs |

Every flow had a sample count and a p90 (10,000 of 10,000), and each
histogram counted exactly the 1,000,001 packets TRex received. Run 2's jitter
share, 0.049%, is the highest seen so far on a healthy UPF, against a
placeholder limit of 0.1%.

### A read over gRPC's 4 MiB default

`qos_metrics` alone with 80,000 flows (`patches/qos-metrics-80k-flows.diff`,
which lifts its latency limits), on a UPF started with
`upf.sh start --table-size pdrLookup=100000`, restarted before each run:

| Label | PTF at | Result |
|---|---|---|
| `large-read-control` | `4448b38ff`: the BESS change, without the receive-limit commit | Error: `RESOURCE_EXHAUSTED`, "Received message larger than max (4358194 vs. 4194304)" |
| `large-read-head` | `e3f29c4ab`: the PR's head, with the 64 MiB limit | Passed: 80,000 of 80,000 flows with counts and a p90, 1,000,001 samples in each histogram |

So with the histogram counts, a read of 80,000 flows is 4.36 MB, about 54
bytes a flow: smaller than the 74 bytes estimated beforehand, since the real
values encode shorter, but over the limit. In the control, BESS had already
cleared the table it sent, so that interval's counts were lost, as #1448
describes. With 80,000 flows each gets about 12 packets; the post-QoS
downlink mean was 5.9 µs and the flows' p90 14 µs (latency) and 8 µs
(jitter), so a p90 from so few packets runs high. Installing the 80,000
flows took most of each run's 14 minutes.

## 2026-12-07: #1424 on hardware

[omec-project/upf#1424], URR volume quotas enforced at QER gates, at its head
`58bda4a0a`, on the same experiment, after #1448's runs. The maintainers
asked for it to be tested on native BESS. It was the PFCP harness's first run
on hardware ([harness.md](harness.md)). Raw results are under
`results/2026-12-07/pr1424/`.

### The datapath: gate 7, and PTF

`up4.bess` loaded with the PR's new gate: output gate 7 of `appQERLookup`
goes to `appQERQuotaDrop`, and of `sessionQERLookup` to
`sessionQERQuotaDrop`, each with BESS's Track hook.

On a UPF started without usage reporting, unary passed 5/5 and linerate 6/6
(`pr-1424`). `baseline`'s p99.9 then rose run by run on that UPF: 90, 400,
1,000 and 1,000 µs in the linerate run and three `baseline` runs after it
(`pr-1424-baseline`); its p50 and p99 stayed at 30 and 50 µs. That is #1392's
slowdown, not the PR's: #1424 is based on `d7652e834`, five commits behind
`main` and before #1442, which stops it (`main` at that point went 60, 400,
600 µs on 2026-12-03). A rebase onto `main` would show #1424's own numbers.

### Quota scenarios

With `upf.sh start --usage-reporting --urr-poll-interval 1s --heartbeats`,
streams of 10k pps of 1000-byte frames (about 10 MB/s):

| Scenario | Result |
|---|---|
| `smoke/pfcp` | Passed: every message accepted over the published PFCP port, TIMQU refused with cause 73, heartbeats answered |
| `quota/exhaust-regrant` | Passed. VOLQU 3.0 s after the traffic started, at 30,098,636 bytes for a 30 MB quota; then all 10k pps went to `appQERLookup` gate 7 and none were delivered. An Update URR of 30 MB reopened it within 1.5 s; the next VOLQU carried 39.3 MB (the new quota and what was counted since the last report), and the traffic stopped again |
| `quota/zero-quota` | Its checks passed: a zero quota at establishment sent all traffic to gate 7 from the start, and a 1 GB grant let it through. It was marked failed only because the harness counted a missing optional report as a failure, since fixed |
| `quota/rating-groups` | Passed. Two rating groups by application port, 5k pps each: after group 1's VOLQU, it was dropped at gate 7 (5,000 pps) while group 2 was delivered in full, with no report for group 2 |
| `quota/no-volqu` | Passed: a quota without VOLQU stopped the traffic at gate 7 with no report |
| `quota/remove-urr` | Passed: removing the exhausted URR (and it from the PDRs) returned its final usage with TERMR in the modification response and reopened the gate |
| `quota/refused-report` | Passed: a VOLQU report refused with cause 64 came again at the next poll (seqn 1); the traffic stayed stopped |
| `marking/remark` | Passed: after a modification gave both PDRs a second QER and moved the session QER, uplink and downlink were still delivered in full; a quota then stopped both |
| `quota/exhaust-ul` | Failed at a 1 s poll: see below. At the default 5 s poll (`pr-1424-poll5s`, as now committed) it passed: VOLQU at 74.6 MB for a 30 MB quota, a poll's worth over, then gate 7, and a grant reopened it |

### Uplink usage isn't read at a 1 s poll

At `urr_poll_interval` 1s no uplink VOLQU came: uplink traffic ran on past its
quota, and its deletion report counted 0 bytes. `pfcpiface` gives a poll's
FlowMeasure reads 4/5 of the interval (`usage_monitor.go:171`), 800 ms here.
Every read of `postULQosFlowMeasure` missed that deadline from the UPF's
start, idle or not (682 `DeadlineExceeded` in 12 minutes), and
`postDLQosFlowMeasure` missed it 31 times, so uplink usage was never counted
and downlink only mostly. Each read clears a table of `conf/upf.jsonc`'s
200,000 entries. With the default 5 s poll (a 4 s deadline), no read failed
outside the pauses below, and `exhaust-ul` stopped uplink at gate 7 and
reopened it on a grant. The 1 s poll's `pfcpiface` log was lost with its
container on the restart; the counts were taken before it.

The PR accepts any interval of at least 1s. When a read misses, its usage
isn't counted, so a short interval on a large table lets traffic run past a
quota with only warnings in the log.

### A gate write that doesn't finish

`quota/stall-recovery`, at the default 5 s poll, with
`scripts/stall-bess.sh 21 44` on the upf node pausing the `bess` container
for 10 s around each of two modifications. The grant's datapath write timed
out (`appQERLookup add did not complete`); the next poll, still paused, logged
"the datapath did not take the quota gates of session …; they are written
again at the next poll"; the first poll after the pause wrote the gate (`quota
gates of session … changed`), and the traffic was delivered. The zero quota's
write went the same way, and the traffic then stopped at gate 7. The
modifications were answered as accepted after about 1 s, as the PR describes.
Four earlier attempts, whose pauses came after the scenario had finished, are
not kept; the harness's log on the node arrives only at the end, and polling
it over ssh was too slow.

## 2026-12-08: #1424 rebased

gab-arrobo rebased [omec-project/upf#1424] onto `main` (`d9b7c2857`, which
has #1442 and #1448) after the 2026-12-07 report; its head is now
`6dd879574`. `git range-diff` shows the same patch as `58bda4a0a`. Rerun on
the same experiment, with the same steps; raw results are under
`results/2026-12-08/pr1424-rebased/`.

- PTF, on a UPF without usage reporting: unary 5/5, linerate 6/6
  (`pr-1424-rebased`), including #1448's `qos_metrics` checks (10,000
  counted and quantile flows in each module). `baseline`'s p99.9 stayed flat
  over the linerate run and three `baseline` runs after it: 60, 60, 50 and
  60 µs (p50 30, p99 50), where `58bda4a0a` went 90, 400, 1,000, 1,000 µs.
  #1442 stops #1392's slowdown with the PR's changes too.
- Quota scenarios at a 1 s poll (`pr-1424-rebased`): `smoke/pfcp`,
  `exhaust-regrant`, `zero-quota` (its optional report skipped),
  `rating-groups`, `no-volqu`, `remove-urr`, `refused-report` and
  `marking/remark` all passed. The 1 s poll's uplink reads still missed
  their deadline (378 `DeadlineExceeded` in about 3 minutes), as in
  [omec-project/upf#1451].
- At the default 5 s poll (`pr-1424-rebased-poll5s`): `exhaust-ul` passed
  (VOLQU at 42.6 MB for a 30 MB quota, then gate 7, and a grant reopened it),
  and `stall-recovery` passed at the first attempt, with `stall-bess.sh 21 44`
  pausing BESS at +21.1 s and +44.1 s. The log shows the same sequence as
  before: `appQERLookup add did not complete`, "the datapath did not take the
  quota gates … written again at the next poll", and `quota gates of session
  … changed` at the first poll after each pause.

## 2026-12-09: #1458 on hardware

[omec-project/upf#1458] has `main` build the datapath
(`NewPFCPIface(conf, NewBESS(*bessAddr))`) and stop the agent by cancelling
`Run`'s context on SIGINT or SIGTERM. Tested at its head `8ad89a555`, which
merges `main` at `7cb76e91d` (with #1455 and #1459), on a new experiment
(trex `c220g5-120102`, upf `c220g5-120103`, Wisconsin). Raw results are under
`results/2026-12-09/pr1458/`.

| Check | Result |
|---|---|
| PTF, UPF without usage reporting | unary 5/5, linerate 6/6; `baseline` p50/p99/p99.9 30/50/60 µs; `qos_metrics` counted 10,000 flows per module, post-QoS downlink slow share 0.004% |
| Harness at a 1 s poll (`pr-1458-poll1s`) | `smoke/pfcp`, `exhaust-regrant`, `rating-groups`, `refused-report`, `remove-urr`, `zero-quota` and `marking/remark` passed; `no-volqu` failed once, then passed 2 of 3 (below) |
| Harness at the default 5 s poll (`pr-1458-poll5s`) | `exhaust-ul` passed; `stall-recovery` aborted once on a harness timeout (below), then passed, with "did not take the quota gates" and "quota gates … changed" after each pause |
| Shutdown | `docker stop bess-pfcp` took 0.23 s; exit code 0; the log shows "stopping the agent: terminated signal received", then the HTTP server, PFCP node and BESS connection closing |
| GTP-U path monitoring (`pr-1458-pathmon`) | `upf.sh start --gtpu-path-monitoring` set it for both sides: BESS has the `gtpuPathMonitoring` module, pfcpiface logged `EnableGtpuPathMonitoring:true`; `smoke/pfcp` passed with no path-monitoring errors. No gNB answers echoes here, so the module counted no packets |

The agent connected to BESS at `localhost:10514`, the `-bess` default `main`
now owns. It still logs "SetUpfInfo bess" and the address at ERROR level, as
`main` did before.

The first harness pass ran every quota scenario at the 5 s poll, which was a
mistake in the plan: all but `exhaust-ul` and `stall-recovery` are timed for
1 s ([harness.md](harness.md)). `exhaust-regrant`, `no-volqu` and
`refused-report` failed there on timing (a 76 MB report for a 30 MB quota, a
gate closed mid-measurement, a report waited for 5 s), and passed at 1 s.

### `no-volqu` at a 1 s poll

`no-volqu`'s 20 MB quota should close the gate about 2 s in. In the failing
run it closed at +8 s: the downlink reads missed `pfcpiface`'s 800 ms deadline
for eight polls in a row, so its usage wasn't counted until then
([omec-project/upf#1451]). This UPF missed downlink reads more often than on
2026-12-07: 37 times in under 3 minutes (uplink every poll), against 31 in 12
minutes then. Nothing on the read path changed between `6dd879574` (tested
2026-12-08) and this head. Three reruns: two passed, one delivered 22% in its
window.

### `stall-recovery`'s second measurement

Its measurement at +41.6 s (a 2 s window, which takes about 2.5 s here) read
the BESS gate counters at +44.1 s, as the second pause froze BESS, and the
read's 5 s timeout aborted the scenario. The UPF behaved: the first pause's
gate write was retried and taken at the next poll. The scenario has about
0.4 s of margin before the second pause; it passed on the rerun.

### A retransmitted Session Modification is processed twice

In `smoke/pfcp`, the Session Modification that removes ue2's URR took 1.2 s to
answer, and the harness retransmitted it after 1 s. The agent answered both:
cause 1 for the original, then cause 73 for the retransmission ("URR 1 not
found", from #1459's check), since it had processed it again. TS 29.244 asks
a UPF to answer a duplicate request with its original response; `pfcpiface`
does this for Session Deletion only (`messages_session.go`). The harness
takes the first response, so the scenario passed. Not from #1458; reported as
[omec-project/upf#1461].

## Plan: route control in Go on hardware

[omec-project/upf#1493] put the Go route controller, `routectl`, in the pfcp
image. It replaces `route_control.py` (plan:
[`plans/route-control-go.md`][route-control-go]), and its delivery plan's
step 7 is validation. The parity traces need bgrewell's harness; the checks
below don't, and they cover the plan's "recovers without manual action" item.

`upf.sh start --route-control go` runs `/bin/routectl` from the
`upf-pfcp` image in the `bess-routectl` container, in the `pause` namespace
like the Python. It reads `access` and `core` from `upf.jsonc` and serves
`/status` and `/metrics` on port 8081 (published, behind the same firewall
rule as BESS's ports). `upf.sh status` prints `/status`. Without the option,
or with `--route-control python`, nothing changes.

Build `main` at a commit that includes #1493, and pass `ptf.sh` the same full
SHA. Record each step's commands and output under
`results/<date>/routectl/`. Shorthands on the upf node:

```
bessctl() { docker exec bess ./bessctl "$@"; }
routes() { for m in accessRoutes coreRoutes; do bessctl command module "$m" dump EmptyArg; done; }
status() { curl -s localhost:8081/status | python3 -m json.tool; }
```

1. **Python baseline.** `upf.sh start` (Python). Save `routes` and
   `bessctl show pipeline`. Run PTF unary and linerate.
2. **Go from a cold start.** `upf.sh start --route-control go`. Save
   `routes`, `bessctl show pipeline` and `status`, and compare with step 1:
   the same routes, gates and next-hop modules (`<if>DstMAC<MAC>`), or each
   difference explained by the plan's rules (for example, the default route
   on `access` going to the drop gate). Run PTF unary and linerate; restart
   the UPF before each linerate run, as usual.
3. **Go adopts the Python's graph.** `upf.sh start` (Python), then replace
   only the controller:
   `docker rm -f bess-routectl` and the `docker run` that `upf.sh` uses for
   `go`. Expect the first reconcile to change nothing (`status`: no routes
   set or removed), and `routes` to match step 1.
4. **`routectl` restart.** `docker restart bess-routectl`. Expect the first
   reconcile to change nothing, and no gap in traffic: run PTF unary during
   the restart.
5. **`bessd` restart.** `docker restart bess`, then
   `docker exec bess ./bessctl run up4`, as `upf.sh start` does. Until `up4`
   recreates the `Routes` modules, `routectl`'s reconciles fail and back off
   (up to 5 s). Expect it to reconnect and program every route without help;
   record the time from `up4` finishing to `routes` matching step 2, and
   run PTF unary after.
6. **Gateway MAC change.** On the upf node,
   `ip netns exec pause ip neigh replace 198.19.0.2 lladdr 02:00:00:00:00:01 dev core`.
   Expect within a second a new `coreDstMAC020000000001` module with the
   default route on its gate. The old module, emptied by that batch, is
   destroyed by a later reconcile, within 30 s. Put the real MAC back (`PORT1_PEER_MAC` in `ports.env`) and
   run PTF unary.
7. **A route removed by hand.** Remove the gNB route:
   `bessctl command module accessRoutes delete IPLookupCommandDeleteArg '{"prefix": "11.1.1.128", "prefix_len": 25}'`.
   (Not the default route: `IPLookup` keeps that apart, on its default
   gate.) Nothing in the kernel changes, so only the 30 s safety timer
   notices: expect the route back within 30 s. (The Python never restores
   it; that is one of the bugs the plan lists.)
8. **Timings.** After the steps, save `curl -s localhost:8081/metrics`:
   reconcile counts by result, and `routectl_step_duration_seconds` for
   dump, read, apply and probe. These check the pacing values the plan's
   open question 4 asks about (100 ms debounce, 30 s timer, 3 s probe
   interval, 100 ms to 5 s backoff).

**What this doesn't cover: probes.** The testbed's neighbors are static
(`ip neigh replace … lladdr`), so they are PERMANENT, and `routectl` doesn't
probe those. A probe's ARP also couldn't reach TRex: the kernel slow path
doesn't start ([Known issues](#known-issues)). Testing probes needs the `bess`
container with `--cap-add NET_ADMIN` and a neighbor left to resolve, and TRex
answering ARP; it's left for a later run.

## Upstream fixes

In dependency order, with their state on 2026-12-07:

1. **BESS `FlowMeasure` followers** read the retired table after a flip with
   no traffic: done, omec-project/upf#1402.
2. **PTF `getSessionStats()`** flips, then reads and clears the retired table:
   [omec-project/upf#1442], merged 2026-12-04.
3. **`qos_metrics`** reads after the traffic and checks things that can fail:
   [omec-project/upf#1448], for [omec-project/upf#1443]. Tested on hardware
   2026-12-07; its limits are still to be agreed.
4. **PFCP agent** describes its collector without reading the stats, so
   startup doesn't flip: [omec-project/upf#1442], merged.
5. **BESS `FlowMeasure` read** returns the whole histogram, and the agent and
   PTF accept reads over 4 MiB: in [omec-project/upf#1448], with 3.

## Known issues

- **The UPF's kernel slow path doesn't start.** `up4.log` shows
  `Mirror veth interface: access misconfigured: errno=1 (EPERM ...),
  rte_eth_dev_start() failed`, and the same for `core`. `conf/ports.py` gives
  each DPDK port an `af_packet` port on its veth peer, so that ARP and ICMP for
  the UPF's own addresses reach the kernel; starting it needs network admin
  rights the `bess` container doesn't have (`--cap-add IPC_LOCK` only, as in
  upstream's `docker_setup.sh` for DPDK mode). `conf/ports.py` catches the
  error and continues without the slow path. The PTF tests don't need it:
  they send traffic through the UPF, and `upf.sh` installs the TRex ports as
  static neighbors. Tests that need ARP or ICMP through the UPF, such as the
  routing and neighbor scenarios, will need `--cap-add NET_ADMIN` and possibly
  `NET_RAW`.

## The PFCP harness

The PTF suites program BESS directly, so nothing so far exercised
`pfcpiface`. [`harness/`](../harness) plays the control plane from the trex
node, sends each session's traffic from TRex and reads BESS's QoS gate
counters, driven by YAML scenarios under [`scenarios/`](../scenarios); see
[harness.md](harness.md). It was written to test omec-project/upf#1424's URR
volume quota, which the maintainers asked us to check on native BESS, and
was tested on a laptop against that PR's `pfcpiface` with `pkg/fake_bess`,
PFCP only, then ran on hardware on 2026-12-07
([below](#2026-12-07-1424-on-hardware)).

## Next

- Run the [route control in Go plan](#plan-route-control-in-go-on-hardware).
- Follow [omec-project/upf#1461], retransmitted Session Modifications being
  processed twice.
- Give `stall-recovery` more margin before its second pause.
- Follow [omec-project/upf#1451], the 1 s poll's missed uplink reads.
- Propose limits on [omec-project/upf#1448] from the healthy runs, once the
  maintainers answer its questions.
- The rest of phase 3 in [plan.md](plan.md#phase-3-tests-for-the-1292-refactor):
  `test/integration` on the upf node, routing and neighbor scenarios, and
  restart and reconciliation tests.

[omec-project/upf#1292]: https://github.com/omec-project/upf/issues/1292
[omec-project/upf#1448]: https://github.com/omec-project/upf/pull/1448
[omec-project/upf#1392]: https://github.com/omec-project/upf/issues/1392
[omec-project/upf#1442]: https://github.com/omec-project/upf/pull/1442
[omec-project/upf#1424]: https://github.com/omec-project/upf/pull/1424
[omec-project/upf#1443]: https://github.com/omec-project/upf/issues/1443
[omec-project/upf#1451]: https://github.com/omec-project/upf/issues/1451
[omec-project/upf#1458]: https://github.com/omec-project/upf/pull/1458
[omec-project/upf#1461]: https://github.com/omec-project/upf/issues/1461
[omec-project/upf#1493]: https://github.com/omec-project/upf/pull/1493
[route-control-go]: https://github.com/omec-project/upf/blob/main/plans/route-control-go.md
