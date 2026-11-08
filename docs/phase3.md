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
same number of runs on `main`.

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

- The rest of phase 3 in [plan.md](plan.md#phase-3-tests-for-the-1292-refactor):
  `test/integration` on the upf node, routing and neighbor scenarios, and
  restart and reconciliation tests.

[omec-project/upf#1292]: https://github.com/omec-project/upf/issues/1292
[omec-project/upf#1392]: https://github.com/omec-project/upf/issues/1392
