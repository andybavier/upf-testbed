# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
"""Runs a scenario: a YAML list of steps against one UPF, recording every
PFCP message, usage report, measurement and check. See docs/harness.md."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import pfcp
from .session import Addresses, Session, SpecError
from .units import duration_s, size_bytes

log = logging.getLogger(__name__)

STEP_KINDS = {"establish", "modify", "delete", "start", "stop", "wait", "measure",
              "expect", "wait_report", "report_policy", "mark_reports", "note"}


class ScenarioError(Exception):
    """A step that can't go on: the rest of the steps are skipped."""


@dataclass
class Check:
    step: int
    kind: str
    ok: bool | None  # None: skipped
    detail: str


@dataclass
class Measurement:
    window: float
    streams: dict = field(default_factory=dict)  # name -> {tx_pps, rx_pps, delivered, ...}
    gates: dict = field(default_factory=dict)  # module -> {gate: pps}


def load(path) -> dict:
    with open(path) as f:
        scenario = yaml.safe_load(f)
    unknown = set(scenario) - {"name", "description", "requires", "sessions", "streams", "steps"}
    if unknown:
        raise SpecError(f"{path}: unknown top-level fields {sorted(unknown)}")
    for i, step in enumerate(scenario.get("steps", []), 1):
        kind = next(iter(step)) if isinstance(step, dict) and len(step) == 1 else None
        if kind not in STEP_KINDS:
            raise SpecError(f"{path}: step {i} must be one of {sorted(STEP_KINDS)}: {step!r}")
    scenario.setdefault("name", Path(path).stem)
    return scenario


def _matches(r: pfcp.UsageReport, want: dict, sessions: dict[str, Session]) -> bool:
    if "session" in want and r.cp_seid != sessions[want["session"]].cp_seid:
        return False
    if "urr" in want and r.urr_id != int(want["urr"]):
        return False
    if "trigger" in want and want["trigger"].upper() not in r.triggers:
        return False
    if "source" in want and r.source != want["source"]:
        return False
    return True


class Runner:
    def __init__(self, scenario: dict, client, out: Path, addrs: Addresses,
                 traffic=None, bess=None):
        self.scenario, self.client, self.out = scenario, client, out
        self.addrs, self.traffic, self.bess = addrs, traffic, bess
        self.sessions = {name: Session.from_spec(name, spec)
                         for name, spec in (scenario.get("sessions") or {}).items()}
        self.established: set[str] = set()
        self.checks: list[Check] = []
        self.cursor = 0
        self.measure: Measurement | None = None
        self.t0 = time.monotonic()
        out.mkdir(parents=True, exist_ok=True)
        self._events = (out / "events.jsonl").open("w")
        client.on_message = self._on_pfcp
        client.responses.clear()
        if traffic is not None:
            traffic.clear()
            for name, spec in (scenario.get("streams") or {}).items():
                traffic.define(name, spec, self.sessions[spec["session"]])

    # --- recording ---------------------------------------------------------

    def event(self, event: str, **data):
        rec = {"t": round(time.monotonic() - self.t0, 3), "event": event, **data}
        self._events.write(json.dumps(rec, default=str) + "\n")
        self._events.flush()

    def _on_pfcp(self, direction, msg):
        self.event("pfcp", dir=direction, type=int(msg.message_type),
                   seq=int(msg.seq), summary=msg.payload.summary(), hex=bytes(msg).hex())

    def check(self, step, kind, ok, detail):
        c = Check(step, kind, ok, detail)
        self.checks.append(c)
        self.event("check", **c.__dict__)
        mark = {True: "PASS", False: "FAIL", None: "SKIP"}[ok]
        log.info("  %s %s: %s", mark, kind, detail)

    # --- steps -------------------------------------------------------------

    def run(self) -> bool:
        steps = self.scenario.get("steps", [])
        log.info("scenario %s: %d steps", self.scenario["name"], len(steps))
        aborted = None
        try:
            for i, step in enumerate(steps, 1):
                (kind, arg), = step.items()
                log.info("step %d: %s %s", i, kind, "" if arg is None else json.dumps(arg, default=str))
                self.event("step", step=i, action=kind, arg=arg)
                getattr(self, f"do_{kind}")(i, arg)
        except (ScenarioError, pfcp.PFCPError, SpecError) as e:
            aborted = str(e)
            log.error("aborted: %s", e)
            self.event("aborted", reason=aborted)
        except Exception as e:  # noqa: BLE001 - a harness bug: record it, clean up
            aborted = f"{type(e).__name__}: {e}"
            log.exception("aborted")
            self.event("aborted", reason=aborted)
        finally:
            self.cleanup()
        self.check_duplicate_responses()
        ok = aborted is None and all(c.ok is not False for c in self.checks)
        summary = {
            "scenario": self.scenario["name"],
            "passed": ok,
            "aborted": aborted,
            "checks": [c.__dict__ for c in self.checks],
            "reports": [r.as_dict() for r in self.client.reports],
            "heartbeats_answered": self.client.heartbeats,
        }
        (self.out / "summary.json").write_text(json.dumps(summary, indent=2, default=str) + "\n")
        return ok

    def close(self):
        self.client.on_message = lambda direction, msg: None
        self._events.close()

    def cleanup(self):
        if self.traffic is not None:
            try:
                self.traffic.stop("all")
            except Exception:  # noqa: BLE001
                log.exception("stopping traffic")
        for name in list(self.established):
            try:
                self.do_delete(0, name)
            except Exception:  # noqa: BLE001
                log.exception("deleting session %s", name)

    def _session(self, name) -> Session:
        if name not in self.sessions:
            raise SpecError(f"no session {name!r}")
        return self.sessions[name]

    def _expect_cause(self, step, what, resp, want):
        got = pfcp.cause_of(resp)
        self.check(step, f"{what} cause", got == want, f"cause {got}, expected {want}")
        return got == want

    def do_establish(self, step, arg):
        arg = arg if isinstance(arg, dict) else {"session": arg}
        s = self._session(arg["session"])
        resp = self.client.request(s.establishment(self.client, self.addrs), seid=0)
        want = arg.get("expect_cause", pfcp.CAUSE_ACCEPTED)
        ok = self._expect_cause(step, f"establish {s.name}", resp, want)
        if pfcp.cause_of(resp) == pfcp.CAUSE_ACCEPTED:
            fseid = pfcp.find(resp.IE_list, pfcp.P.IE_FSEID)
            s.up_seid = int(fseid.seid)
            self.client.up_seids[s.cp_seid] = s.up_seid
            self.established.add(s.name)
        if not ok and want == pfcp.CAUSE_ACCEPTED:
            raise ScenarioError(f"session {s.name} was not established")

    def check_duplicate_responses(self):
        """Fails the scenario if the UPF answered a request and its
        retransmission differently: a retransmission is answered with the
        original response (TS 29.244 clause 6.4). It covers retransmissions
        the client's own timer sent, as well as the `retransmit` option's."""
        for seq, responses in sorted(self.client.differing_responses().items()):
            causes = [pfcp.cause_of(pfcp.P.PFCP(r).payload) for r in responses]
            self.check(0, f"responses to sequence number {seq}", False,
                       f"{len(responses)} different responses, causes {causes}")

    def _request(self, step, what, body, seid, retransmit):
        """Sends a request; with `retransmit`, sends it again once answered and
        checks that the retransmission gets the same response."""
        if not retransmit:
            return self.client.request(body, seid=seid)
        first, second = self.client.request_retransmitted(body, seid=seid)
        a, b = pfcp.P.PFCP(first).payload, pfcp.P.PFCP(second).payload
        self.check(step, f"{what} retransmission", first == second,
                   "answered with the same response" if first == second else
                   f"answered with cause {pfcp.cause_of(b)}, the original with cause {pfcp.cause_of(a)}")
        return a

    def do_modify(self, step, arg):
        arg = dict(arg)
        s = self._session(arg.pop("session"))
        want = arg.pop("expect_cause", pfcp.CAUSE_ACCEPTED)
        retransmit = arg.pop("retransmit", False)
        if s.name not in self.established:
            raise ScenarioError(f"session {s.name} isn't established")
        body, new = s.modification(arg, self.addrs)
        resp = self._request(step, f"modify {s.name}", body, s.up_seid, retransmit)
        self.client.add_reports(pfcp.usage_reports(resp, "modification", s.cp_seid))
        if self._expect_cause(step, f"modify {s.name}", resp, want) and want == pfcp.CAUSE_ACCEPTED:
            new.up_seid = s.up_seid
            self.sessions[s.name] = new

    def do_delete(self, step, arg):
        arg = arg if isinstance(arg, dict) else {"session": arg}
        s = self._session(arg["session"])
        resp = self._request(step, f"delete {s.name}", pfcp.P.PFCPSessionDeletionRequest(IE_list=[]),
                             s.up_seid, arg.get("retransmit", False))
        self.client.add_reports(pfcp.usage_reports(resp, "deletion", s.cp_seid))
        self.established.discard(s.name)
        if step:
            self._expect_cause(step, f"delete {s.name}", resp, pfcp.CAUSE_ACCEPTED)

    def do_start(self, step, arg):
        names = arg if isinstance(arg, list) else [arg]
        if self.traffic is None:
            return self.check(step, "start", None, "no traffic generator (--no-traffic)")
        self.traffic.start(names)

    def do_stop(self, step, arg):
        if self.traffic is None:
            return
        self.traffic.stop(arg if arg == "all" or isinstance(arg, list) else [arg])

    def do_wait(self, step, arg):
        time.sleep(duration_s(arg))

    def do_note(self, step, arg):
        log.info("  note: %s", arg)

    def do_report_policy(self, step, arg):
        with self.client.reports_cond:
            self.client.report_policy = pfcp.ReportPolicy(
                refuse=int(arg.get("refuse", 0)), cause=int(arg.get("cause", pfcp.CAUSE_REJECTED)))

    def do_mark_reports(self, step, arg):
        with self.client.reports_cond:
            self.cursor = len(self.client.reports)

    def do_measure(self, step, arg):
        arg = arg or {}
        window = duration_s(arg.get("window", "3s"))
        m = Measurement(window=window)
        c0 = self.traffic.counters() if self.traffic else {}
        g0 = self.bess.snapshot() if self.bess else {}
        t0 = time.monotonic()
        time.sleep(window)
        c1 = self.traffic.counters() if self.traffic else {}
        g1 = self.bess.snapshot() if self.bess else {}
        dt = time.monotonic() - t0
        for name in c1:
            d = c1[name] - c0.get(name, c1[name])
            m.streams[name] = {
                "tx_pps": round(d.tx_pkts / dt, 1), "rx_pps": round(d.rx_pkts / dt, 1),
                "tx_bps": round(d.tx_bytes * 8 / dt), "rx_bps": round(d.rx_bytes * 8 / dt),
                "delivered": round(d.rx_pkts / d.tx_pkts, 4) if d.tx_pkts else None,
            }
        for module, gates in g1.items():
            m.gates[module] = {g: round((n - g0.get(module, {}).get(g, 0)) / dt, 1)
                               for g, n in gates.items()}
        self.measure = m
        self.event("measure", step=step, window=round(dt, 3), streams=m.streams, gates=m.gates)
        for name, s in m.streams.items():
            log.info("  %s: tx %.0f pps, rx %.0f pps, delivered %s",
                     name, s["tx_pps"], s["rx_pps"], s["delivered"])
        for module, gates in m.gates.items():
            busy = {g: p for g, p in gates.items() if p}
            log.info("  %s gates (pps): %s", module, busy or "idle")

    def do_expect(self, step, arg):
        for kind, want in arg.items():
            fn = getattr(self, f"expect_{kind}", None)
            if fn is None:
                raise SpecError(f"step {step}: unknown expectation {kind!r}")
            for w in want if isinstance(want, list) else [want]:
                fn(step, w)

    def _bounds(self, value, want, fmt=str):
        lo, hi = want.get("min"), want.get("max")
        ok = value is not None and (lo is None or value >= lo) and (hi is None or value <= hi)
        rng = f"[{'' if lo is None else fmt(lo)}, {'' if hi is None else fmt(hi)}]"
        return ok, f"{fmt(value) if value is not None else None} in {rng}"

    def expect_delivered(self, step, want):
        """The share of a stream's packets that came out of the UPF during the
        last measure."""
        name = want["stream"]
        if self.measure is None or name not in self.measure.streams:
            return self.check(step, f"delivered {name}", None, "no measurement of the stream")
        ok, detail = self._bounds(self.measure.streams[name]["delivered"], want)
        self.check(step, f"delivered {name}", ok, detail)

    def expect_gate(self, step, want):
        """Packets per second through a QoS module's gate during the last
        measure: gate 5 is the control plane's closed gate, 7 the quota's."""
        module, gate = want.get("module", "appQERLookup"), int(want["gate"])
        if self.measure is None or module not in self.measure.gates:
            return self.check(step, f"{module} gate {gate}", None, "no BESS counters (--no-bess)")
        pps = self.measure.gates[module].get(gate, 0.0)
        ok, detail = self._bounds(pps, want, lambda v: f"{v} pps")
        self.check(step, f"{module} gate {gate}", ok, detail)

    def expect_no_report(self, step, want):
        """No usage report matching `want` since the last mark_reports or
        wait_report."""
        with self.client.reports_cond:
            found = [r for r in self.client.reports[self.cursor:]
                     if _matches(r, want, self.sessions)]
        self.check(step, f"no report {want}", not found,
                   f"{len(found)} found" + (f": {found[0].as_dict()}" if found else ""))

    def do_wait_report(self, step, arg):
        """Waits for a usage report matching session, urr, trigger and source,
        after the last one matched, and checks its volume."""
        timeout = duration_s(arg.get("timeout", "15s"))
        want = {k: arg[k] for k in ("session", "urr", "trigger", "source") if k in arg}
        start = time.monotonic()
        deadline = start + timeout
        found = None
        with self.client.reports_cond:
            while found is None:
                for i in range(self.cursor, len(self.client.reports)):
                    if _matches(self.client.reports[i], want, self.sessions):
                        found = self.client.reports[i]
                        self.cursor = i + 1
                        break
                else:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self.client.reports_cond.wait(left)
        label = f"report {want}"
        if found is None:
            required = arg.get("required", True)
            # A report the scenario only records is skipped, not failed.
            self.check(step, label, False if required else None, f"none within {timeout:g}s")
            if required:
                raise ScenarioError(f"step {step}: no {label}")
            return
        waited = found.received - start
        self.check(step, label, True,
                   f"after {max(waited, 0):.1f}s: seqn {found.seqn}, triggers "
                   f"{sorted(found.triggers)}, volume {found.total}")
        if "volume_min" in arg or "volume_max" in arg:
            bounds = {"min": size_bytes(arg["volume_min"]) if "volume_min" in arg else None,
                      "max": size_bytes(arg["volume_max"]) if "volume_max" in arg else None}
            ok, detail = self._bounds(found.total, bounds)
            self.check(step, "report volume", ok, detail)
