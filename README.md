# upf-testbed

A [CloudLab](https://www.cloudlab.us) profile and scripts for testing the
[OMEC UPF](https://github.com/omec-project/upf) on physical hosts with DPDK
NICs: a TRex traffic generator and a BESS UPF connected by L2 links.

The testbed has two goals:

1. Run the UPF's PTF unary and linerate tests on real hardware. This
   validated [omec-project/upf#1331].
2. Give contributors a repeatable environment for testing larger UPF changes,
   such as the control-plane refactor in [omec-project/upf#1292].

Status: phases 1 and 2 are done.

- Phase 1 found that TRex v3.05 and later stop receiving on Intel i40e NICs;
  capping DPDK's SIMD width works around it
  ([details](docs/phase1.md#findings)).
- Phase 2 runs the PTF suites against a real UPF built from any branch. With
  #1331, merged upstream, unary passes 5/5 and linerate 6/6. `baseline` needs
  a freshly started UPF ([omec-project/upf#1392];
  [docs/phase2.md](docs/phase2.md)).

Phase 3, tests for the #1292 refactor, is under way: runs now record
linerate statistics, and `scripts/compare.py` compares a branch against
`main` ([docs/phase3.md](docs/phase3.md)). The baseline on `main` is done:
unary 5/5 and linerate 6/6 in each of three runs, with the comparison
thresholds set from how much those runs varied.
On 2026-12-03, [omec-project/upf#1442] ran without restarts and, in an A-B-A
comparison against `main`, stopped #1392's run-over-run slowdown
([details](docs/phase3.md#2026-12-03-1442-on-hardware)).
On 2026-12-07, [omec-project/upf#1448]'s `qos_metrics` checks passed on
hardware, and an 80,000-flow read showed its gRPC limit change is needed
([details](docs/phase3.md#2026-12-07-1448-on-hardware)).
`pfcpiface` itself is tested with a PFCP harness that plays the control
plane and checks what the UPF reports and does to traffic
([docs/harness.md](docs/harness.md)); its first scenarios cover
[omec-project/upf#1424]'s volume quota, which passed them on hardware on
2026-12-07 and again after its rebase on 2026-12-08, except that uplink
usage isn't read at a 1 s poll
([details](docs/phase3.md#2026-12-08-1424-rebased)).
See [docs/plan.md](docs/plan.md).

## Layout

| Path | Purpose |
|---|---|
| `profile.py` | CloudLab profile: `trex` and `upf` nodes joined by access and core links |
| `scripts/startup.sh` | Startup service on each node: IOMMU, hugepages, vfio-pci, then the node's role |
| `scripts/install-trex.sh` | Installs the TRex server in `/opt/trex` |
| `scripts/trex.sh` | Starts and stops the TRex server on the experiment ports |
| `scripts/trex-config.py` | Writes a TRex config from the host's ports and NUMA layout |
| `scripts/wire.sh` | Runs `testpmd` as a wire on the upf node |
| `scripts/phase1.sh` | Runs the phase 1 receive tests and summarizes them |
| `scripts/trex-rx-check.sh` | Checks whether any TRex release receives on this host, using its own client |
| `scripts/rx-check.py` | The client side of `trex-rx-check.sh` |
| `scripts/upf.sh` | Builds the BESS UPF from a branch and runs it in DPDK mode on the upf node, optionally with usage reporting |
| `scripts/upf-config.py` | Writes the UPF config the PTF tests need |
| `scripts/ptf.sh` | Runs the PTF unary or linerate suite from the trex node |
| `scripts/ptf-metrics.py` | Appended to the branch's PTF library to record the TRex statistics tests read |
| `scripts/harness.sh` | Runs harness scenarios from the trex node, in the PTF image of the branch under test |
| `harness/` | The PFCP harness: a scripted control plane, TRex traffic and BESS gate counters |
| `scenarios/` | Harness scenarios, such as the URR volume quota tests in `scenarios/quota/` |
| `tests/` | Offline tests of the harness (`python3 -m unittest discover tests`) |
| `scripts/compare.py` | Compares PTF results between two sets of runs, such as `main` and a branch |
| `scripts/manifest.py` | Reads peer MACs and control addresses from the CloudLab manifest |
| `results/` | Raw results of recorded runs, by date and label |
| `patches/` | Patches to the UPF tree for experiments, applied with `ptf.sh --patch` |

[omec-project/upf#1331]: https://github.com/omec-project/upf/pull/1331
[omec-project/upf#1292]: https://github.com/omec-project/upf/issues/1292
[omec-project/upf#1392]: https://github.com/omec-project/upf/issues/1392
[omec-project/upf#1442]: https://github.com/omec-project/upf/pull/1442
[omec-project/upf#1448]: https://github.com/omec-project/upf/pull/1448
[omec-project/upf#1424]: https://github.com/omec-project/upf/pull/1424
