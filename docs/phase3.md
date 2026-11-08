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

## Upstream fixes

In dependency order:

1. **BESS `FlowMeasure`:** followers should take the active table from the
   leader, not from the last packet, so the old table can be read after a
   flip with no traffic. This affects the agent on any idle UPF too.
2. **PTF `getSessionStats()`:** flip, then read and clear the old table on
   all three modules, as the agent does. That makes `@autocleanup`'s clear
   real and stops scrapes from breaking the suite. It needs fix 1, since the
   clear runs before any traffic.
3. **`qos_metrics`:** read after the traffic (its `FIXME`; also needs fix 1),
   fail when there are no stats, keep the limits inside the histogram's range
   or fail on `above_range`, and check percentiles across flows rather than
   per flow.
4. **PFCP agent, low priority:** list the descriptions in `Describe` instead
   of collecting, so startup doesn't flip.

With 1 and 2, rerun the scrape experiment to settle whether `FlowMeasure` is
behind #1392.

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

## Next

- File the [upstream fixes](#upstream-fixes) as an issue, then rerun the
  scrape experiment once 1 and 2 are in.
- Narrow down #1392: run `baseline` alone several times on one UPF, to see
  whether it degrades without the other tests.
- The rest of phase 3 in [plan.md](plan.md#phase-3-tests-for-the-1292-refactor):
  `test/integration` on the upf node, routing and neighbor scenarios, and
  restart and reconciliation tests.

[omec-project/upf#1292]: https://github.com/omec-project/upf/issues/1292
[omec-project/upf#1392]: https://github.com/omec-project/upf/issues/1392
