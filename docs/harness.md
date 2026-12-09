# The PFCP harness

The PTF suites program BESS directly over gRPC, so they never exercise
`pfcpiface`, the UPF's PFCP agent: its session handling, usage reporting,
quota gates, rollbacks and reconciliation. The harness does. It plays the
control plane from the trex node, sends traffic for the sessions it sets up
from TRex, and reads BESS's gate counters, so a scenario can check what the
UPF answered, what it reported and what it did to the packets.

It is the phase 3 tool for changes to `pfcpiface` ([plan.md](plan.md)); its
first scenarios test the URR volume quota of [omec-project/upf#1424].

## How it works

```text
 trex node                                         upf node
┌─────────────────────────────────┐               ┌──────────────────────────┐
│ harness (in the PTF image)      │── PFCP 8805 ──│ pfcpiface                │
│   PFCP client  ─ scenario steps │── gRPC 10514 ─│ bessd (gate counters)    │
│   TRex client ─────┐            │               │                          │
│ TRex server ◄──────┘  port 0 ───┼── access ─────┼── N3       up4 pipeline  │
│                       port 1 ───┼── core ───────┼── N6                     │
└─────────────────────────────────┘               └──────────────────────────┘
```

- **PFCP** (`harness/pfcp.py`): scapy's PFCP layer, which covers every IE the
  quota needs (Volume Quota, VOLQU, Usage Report, UR-SEQN). The client
  retransmits requests (T1 1 s, N1 3), answers the UPF's Heartbeat Requests,
  and answers and records its Session Report Requests. A scenario can have it
  refuse the next reports with a cause of its choosing. It keeps every
  response by sequence number: a scenario fails if the UPF answered a request
  and its retransmission differently (TS 29.244 clause 6.4), whether the
  client's timer sent the retransmission or a step's `retransmit` did.
- **Sessions** (`harness/session.py`): one session per UE, an uplink PDR
  matched by the UPF's N3 TEID and a downlink PDR by the UE address, FARs that
  forward to core and encapsulate to the gNB, and the scenario's QERs and
  URRs. Updates of PDRs, FARs and QERs send the whole rule, as `pfcpiface`
  replaces it; an Update URR sends only the fields the step gives, since a
  Volume Quota in it grants a new quota.
- **Traffic** (`harness/traffic.py`): each stream carries TRex's latency
  signature, which TRex counts on the receiving port after the UPF has
  encapsulated or decapsulated the packet, so every stream has its own tx and
  rx counts, as in the PTF's `qos_metrics` test. Downlink leaves TRex port 1
  as plain UDP to the UE; uplink leaves port 0 as GTP-U to the N3 address.
  TRex starts and stops a port's streams together, so starting or stopping a
  stream restarts the others on its port.
- **Counters** (`harness/bess.py`): BESS's Track hook counts packets on every
  output gate, read with `GetModuleInfo`. On `appQERLookup` and
  `sessionQERLookup`, gate 5 is the control plane's closed gate and gate 7 the
  quota's (#1424). Reading module info leaves the FlowMeasure buffers alone,
  unlike a `/metrics` scrape.

The harness runs in the `bess-upf-ptf` image built from the UPF branch under
test (as `ptf.sh` builds it), which has the TRex client, scapy 2.8 and the
BESS protobufs, with host networking so the UPF's PFCP messages reach it.

## Running it

On the upf node, start the UPF with what the scenarios need. The quota
scenarios need usage reporting, and a 1 s poll keeps them short:

```bash
sudo ~/upf-testbed/scripts/upf.sh build --ref refs/pull/1424/head
sudo ~/upf-testbed/scripts/upf.sh start --usage-reporting --urr-poll-interval 1s --heartbeats
```

`upf.sh start` publishes UDP 8805 alongside BESS's ports, reachable only from
the trex node. On the trex node, with the PTF image from the same branch:

```bash
cd ~/upf-testbed
sudo scripts/harness.sh --upf-ref refs/pull/1424/head scenarios/quota/*.yaml
```

Each scenario writes `results/<label>/harness/<time>-<name>/` under
`/var/lib/upf-testbed`:

- `events.jsonl`: every step, PFCP message (summary and hex), usage report,
  measurement and check, with its time since the scenario began
- `summary.json`: pass or fail, each check, every usage report

A scenario passes when it ran to the end and no check failed. A failed check
doesn't stop the scenario; a failed establishment, a missing required report
or a PFCP timeout does, and the harness then deletes its sessions.

`--no-traffic --no-bess` runs the PFCP steps alone, against any `pfcpiface`.
`python3 -m harness check SCENARIO...` builds every message without sending
any, and `python3 -m unittest discover tests` runs the offline tests; both need
only scapy and PyYAML.

### On a laptop

`scenarios/smoke/pfcp.yaml` runs against a `pfcpiface` built from the branch
with `pkg/fake_bess` as its datapath. The fake exits on the FlowMeasure reads
that usage reporting makes, so give it a gRPC interceptor that answers those
with an empty response; usage then stays at zero, and no report is generated.
That is how the harness was first tested, against #1424 at `58bda4a0a`.
The fake also has no `sliceMeter` module, so set `slice_rate_limit_config`'s
rates to 0. `scenarios/smoke/retransmit.yaml` runs the same way: against
`main` at `7cb76e91d` its URR removal's retransmission gets cause 73
([omec-project/upf#1461]); with the fix, every retransmission gets the
original response.

## Scenarios

A scenario is a YAML file:

```yaml
description: what it shows
requires: {usage_reporting: true, urr_poll_interval: 1s}  # for the reader

sessions:
  ue1:
    ue_ip: 16.0.0.1
    ul_teid: 0x1001          # the UPF's N3 TEID (default 0x1000)
    dl_teid: 0x2001          # the gNB's TEID (default 0x2000)
    qers: [{id: 1, mbr: 1Gbps}]
    urrs: [{id: 1, measure: [volum], triggers: [volqu], volume_quota: 30MB}]
    # pdrs: default an uplink PDR 1 and a downlink PDR 2, each with every QER
    # and URR; fars: default FAR 1 to core and FAR 2 to access

streams:
  dl: {session: ue1, dir: dl, pps: 10000, size: 1000}

steps:
  - establish: ue1
  - start: dl
  - wait_report: {session: ue1, urr: 1, trigger: volqu, timeout: 10s}
  - measure: {window: 3s}
  - expect: {delivered: {stream: dl, max: 0.01}}
```

Rules:

| Rule | Fields |
|---|---|
| PDR | `id`, `dir` (`ul`, `dl`), `precedence`, `far`, `qers`, `urrs`, `sdf` (a Flow Description; `pfcpiface` matches its port against the application's port on either side of `to assigned`) |
| FAR | `id`, `dir`, `action` (`forward`, `drop`) |
| QER | `id`, `gate`, `ul_gate`, `dl_gate` (`open`, `closed`), `mbr`, `ul_mbr`, `dl_mbr`, `gbr`, `ul_gbr`, `dl_gbr`, `qfi` |
| URR | `id`, `measure` (`volum`, `durat`, `event`), `triggers` (`volqu`, `volth`, `perio`, `timth`, ...), `volume_quota` and `volume_threshold` (a size, or `{total, ul, dl}`), `period`, `time_threshold` |
| Stream | `session`, `dir`, `pps` or `rate`, `size` (the frame, without FCS), `app_port` |

Sizes and rates use decimal prefixes (`30MB`, `1Gbps`); durations take `ms`,
`s`, `min`.

Steps:

| Step | Does |
|---|---|
| `establish: S` or `{session, expect_cause}` | Session Establishment |
| `modify: {session, create_<rule>, update_<rule>, remove_<rule>, expect_cause, retransmit}` | Session Modification; `<rule>` is `pdr`, `far`, `qer` or `urr`; updates and creates take specs, removes take IDs; with `retransmit: true`, the request is sent again once answered, and the retransmission must get the same response |
| `delete: S` or `{session, retransmit}` | Session Deletion |
| `start: [streams]`, `stop: [streams]` or `stop: all` | traffic |
| `wait: 2s` | sleep |
| `measure: {window: 3s}` | each stream's tx and rx rate and delivered share, and each QoS gate's packets per second, over the window |
| `expect: {...}` | checks against the last measure and the reports: `delivered: {stream, min, max}`, `gate: {module, gate, min, max}` (pps), `no_report: {session, urr, trigger, source}` |
| `wait_report: {session, urr, trigger, source, timeout, volume_min, volume_max, required}` | waits for a usage report after the last one matched; `source` is `report`, `modification` or `deletion`; aborts the scenario if none comes, unless `required: false` |
| `mark_reports` | later `no_report` and `wait_report` steps only look at reports after this |
| `report_policy: {refuse: N, cause: 64}` | refuses the next N Session Report Requests |
| `note: text` | logs it |

Cause 1 is Request accepted, 64 Request rejected, 73 Rule creation or
modification Failure (TS 29.244 clause 8.2.1).

## Testing #1424

The quota scenarios, with the UPF started with `--usage-reporting
--urr-poll-interval 1s`. Streams of 10k pps of 1000-byte frames, about 10 MB/s,
use up a 30 MB quota in about 3 s.

| Scenario | Shows |
|---|---|
| `quota/exhaust-regrant.yaml` | downlink stops at the application QER's gate 7 when the quota runs out, with a VOLQU report of at least the quota and at most a poll's worth over; an Update URR with the same quota reopens it, and it stops again |
| `quota/exhaust-ul.yaml` | the same for uplink, at the default 5 s poll |
| `quota/zero-quota.yaml` | a zero quota stops the traffic from establishment; a later quota starts it |
| `quota/rating-groups.yaml` | two rating groups, by application port, each with its own QER and URR: only the one whose quota ran out stops |
| `quota/no-volqu.yaml` | a quota without VOLQU stops the traffic without a report |
| `quota/remove-urr.yaml` | removing an exhausted URR reopens its gate, at the latest at the next poll |
| `quota/refused-report.yaml` | a refused VOLQU report comes again; the traffic stays stopped |
| `marking/remark.yaml` | a modification that moves the session QER keeps traffic flowing in both directions, and a quota still stops it; with usage reporting off, only its first two checks apply |
| `quota/stall-recovery.yaml` | a gate write that doesn't finish is written again at a later poll, for a grant that reopens the gate and a zero quota that closes it; needs the default 5 s poll and BESS paused (below) |

`stall-recovery` needs BESS paused around two of its modifications. Start
the pauses on the upf node first; `stall-bess.sh` waits for the session's
establishment and times them from it, so no clock has to agree across nodes:

```bash
sudo /local/repository/scripts/stall-bess.sh 21 44
```

Then run the scenario from the trex node, and check `docker logs bess-pfcp`
for "the datapath did not take the quota gates" followed by "quota gates of
session … changed". Don't drive the pauses from the harness's console
output: on the trex node it arrives only when the run ends. `events.jsonl`
is written as it goes.

**Keep the 1 s poll for downlink only.** At `urr_poll_interval` 1s, the
reads of `postULQosFlowMeasure` miss `pfcpiface`'s deadline of 4/5 of the
interval on every poll with the example config's 200,000-entry tables, so
uplink usage is never counted. `exhaust-ul` is timed for the default 5 s
poll instead, and `stall-recovery` needs it too: run them on a UPF started
without `--urr-poll-interval`. See
[phase3.md](phase3.md#2026-12-07-1424-on-hardware) for the 2026-12-07 results.

[omec-project/upf#1424]: https://github.com/omec-project/upf/pull/1424
[omec-project/upf#1461]: https://github.com/omec-project/upf/issues/1461
