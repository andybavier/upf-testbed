# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
"""A PFCP control-plane client for the UPF's N4 interface, built on scapy's
PFCP layer.

It sends requests and retransmits them until answered, answers the UPF's
Heartbeat Requests, and answers and records its Session Report Requests, with
a cause the scenario can choose, so a test can refuse a report. It keeps every
response the UPF sends, by sequence number, so a retransmission answered
differently from its original shows (TS 29.244 clause 6.4).
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from dataclasses import dataclass, field

from scapy.contrib import pfcp as P

log = logging.getLogger(__name__)

PFCP_PORT = 8805
NTP_EPOCH_OFFSET = 2208988800

# Message types, TS 29.244 table 7.3-1.
HEARTBEAT_REQ, HEARTBEAT_RESP = 1, 2
ASSOC_SETUP_REQ, ASSOC_RELEASE_REQ = 5, 9
SESSION_EST_REQ, SESSION_MOD_REQ, SESSION_DEL_REQ = 50, 52, 54
SESSION_REPORT_REQ, SESSION_REPORT_RESP = 56, 57
REQUESTS = {HEARTBEAT_REQ, ASSOC_SETUP_REQ, ASSOC_RELEASE_REQ, SESSION_EST_REQ,
            SESSION_MOD_REQ, SESSION_DEL_REQ, SESSION_REPORT_REQ}

CAUSE_ACCEPTED = 1
CAUSE_REJECTED = 64

# Usage Report Trigger flags, as named in TS 29.244 clause 8.2.41.
TRIGGER_FIELDS = ["IMMER", "DROTH", "STOPT", "START", "QUHTI", "TIMTH", "VOLTH",
                  "PERIO", "EVETH", "MACAR", "ENVCL", "MONIT", "TERMR", "LIUSA",
                  "TIMQU", "VOLQU"]


def ntp_now() -> int:
    return int(time.time()) + NTP_EPOCH_OFFSET


def find(ies, cls):
    """The first IE of a class in a list, or None."""
    return next((i for i in ies or [] if isinstance(i, cls)), None)


def find_all(ies, cls):
    return [i for i in ies or [] if isinstance(i, cls)]


def cause_of(msg) -> int | None:
    c = find(getattr(msg, "IE_list", None), P.IE_Cause)
    return int(c.cause) if c is not None else None


@dataclass
class UsageReport:
    """One Usage Report, from a Session Report Request or a modification or
    deletion response."""

    received: float  # time.monotonic()
    source: str  # "report", "modification" or "deletion"
    cp_seid: int
    urr_id: int
    seqn: int | None
    triggers: set[str]
    total: int | None
    uplink: int | None
    downlink: int | None
    cause_sent: int | None = None  # what we answered, for Session Report Requests

    def as_dict(self) -> dict:
        d = dict(self.__dict__)
        d["triggers"] = sorted(self.triggers)
        return d


def parse_usage_report(ur, received, source, cp_seid) -> UsageReport:
    ies = ur.IE_list
    urr = find(ies, P.IE_URR_Id)
    seqn = find(ies, P.IE_UR_SEQN)
    trig = find(ies, P.IE_UsageReportTrigger)
    vol = find(ies, P.IE_VolumeMeasurement)
    triggers = {f for f in TRIGGER_FIELDS if trig is not None and getattr(trig, f, 0)}

    def volume(flag, name):
        if vol is None or not getattr(vol, flag):
            return None
        return int(getattr(vol, name))

    return UsageReport(
        received=received,
        source=source,
        cp_seid=cp_seid,
        urr_id=int(urr.id) if urr is not None else -1,
        seqn=int(seqn.number) if seqn is not None else None,
        triggers=triggers,
        total=volume("TOVOL", "total"),
        uplink=volume("ULVOL", "uplink"),
        downlink=volume("DLVOL", "downlink"),
    )


def usage_reports(msg, source, cp_seid) -> list[UsageReport]:
    now = time.monotonic()
    classes = (P.IE_UsageReport_SRR, P.IE_UsageReport_SMR, P.IE_UsageReport_SDR)
    return [parse_usage_report(i, now, source, cp_seid)
            for i in getattr(msg, "IE_list", None) or [] if isinstance(i, classes)]


@dataclass
class ReportPolicy:
    """How to answer Session Report Requests: refuse the next `refuse` of them
    with `cause`, then accept."""

    refuse: int = 0
    cause: int = CAUSE_REJECTED


@dataclass
class _Pending:
    event: threading.Event = field(default_factory=threading.Event)
    response: object = None


class PFCPError(Exception):
    pass


class PFCPClient:
    """One PFCP association with a UPF.

    `on_message(direction, msg)` is called for every message sent ("tx") or
    received ("rx"), for the run log.
    """

    def __init__(self, upf_ip: str, node_ip: str, local_port: int = PFCP_PORT,
                 t1: float = 1.0, n1: int = 3, on_message=None):
        self.upf = (upf_ip, PFCP_PORT)
        self.node_ip = node_ip
        self.t1, self.n1 = t1, n1
        self.on_message = on_message or (lambda direction, msg: None)
        self.recovery = ntp_now()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", local_port))
        self.sock.settimeout(0.2)
        self._seq = 0
        self._lock = threading.Lock()
        self._pending: dict[int, _Pending] = {}
        # Answers already sent, by (address, seq): a retransmitted request gets
        # the same answer and isn't recorded twice.
        self._answered: dict[tuple, bytes] = {}
        # Every response received, by sequence number, as sent.
        self.responses: dict[int, list[bytes]] = {}
        self.reports: list[UsageReport] = []
        self.reports_cond = threading.Condition()
        self.report_policy = ReportPolicy()
        self.heartbeats = 0
        # CP SEID -> UP SEID, filled in by the session layer, to address the
        # answers to Session Report Requests.
        self.up_seids: dict[int, int] = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._receive, daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        self._thread.join(timeout=2)
        self.sock.close()

    # --- sending -----------------------------------------------------------

    def _next_seq(self) -> int:
        with self._lock:
            self._seq = (self._seq % 0xFFFFFF) + 1
            return self._seq

    def request(self, body, seid: int | None = None, timeout: float | None = None):
        """Sends a request and returns the response, retransmitting every t1
        seconds up to n1 times (TS 29.244 clause 6.4)."""
        return self._send(self._message(body, seid), timeout)

    def request_retransmitted(self, body, seid: int | None = None,
                              timeout: float | None = None):
        """Sends a request, and once it is answered sends it again unchanged, as
        a control plane that lost the response would. Returns both responses,
        each as sent: the second should be the first again."""
        msg = self._message(body, seid)
        self._send(msg, timeout)
        self._send(msg, timeout, retransmission=True)
        seq = int(msg.seq)
        first, second = self.responses[seq][0], self.responses[seq][-1]
        return first, second

    def _message(self, body, seid):
        hdr = P.PFCP(version=1, S=int(seid is not None), seq=self._next_seq())
        if seid is not None:
            hdr.seid = seid
        return hdr / body

    def _send(self, msg, timeout, retransmission=False):
        seq, raw = int(msg.seq), bytes(msg)
        pending = _Pending()
        with self._lock:
            self._pending[seq] = pending
        try:
            for attempt in range(self.n1 + 1):
                self.on_message("retx" if attempt or retransmission else "tx", msg)
                self.sock.sendto(raw, self.upf)
                if pending.event.wait(timeout or self.t1):
                    return pending.response
            raise PFCPError(f"no response to {msg.payload.name} after {self.n1 + 1} tries")
        finally:
            with self._lock:
                self._pending.pop(seq, None)

    def differing_responses(self) -> dict[int, list[bytes]]:
        """The sequence numbers the UPF answered more than once, not always with
        the same response."""
        with self._lock:
            return {seq: list(rs) for seq, rs in self.responses.items() if len(set(rs)) > 1}

    def _answer(self, addr, req, body, seid: int | None = None):
        hdr = P.PFCP(version=1, S=int(seid is not None), seq=req.seq)
        if seid is not None:
            hdr.seid = seid
        msg = hdr / body
        raw = bytes(msg)
        self._answered[(addr, req.seq, req.message_type)] = raw
        if len(self._answered) > 4096:
            self._answered.pop(next(iter(self._answered)))
        self.on_message("tx", msg)
        self.sock.sendto(raw, addr)

    # --- receiving ---------------------------------------------------------

    def _receive(self):
        while not self._stop.is_set():
            try:
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                msg = P.PFCP(data)
            except Exception:  # noqa: BLE001 - log and keep serving
                log.exception("undecodable PFCP message from %s", addr)
                continue
            try:
                self._handle(msg, addr)
            except Exception:  # noqa: BLE001
                log.exception("failed to handle %s", msg.summary())

    def _handle(self, msg, addr):
        mtype = int(msg.message_type)
        if mtype not in REQUESTS:
            self.on_message("rx", msg)
            with self._lock:
                self.responses.setdefault(int(msg.seq), []).append(bytes(msg))
                if len(self.responses) > 4096:
                    self.responses.pop(next(iter(self.responses)))
                pending = self._pending.get(int(msg.seq))
            if pending is not None:
                pending.response = msg.payload
                pending.event.set()
            return

        key = (addr, int(msg.seq), mtype)
        if key in self._answered:
            self.on_message("rx-dup", msg)
            self.sock.sendto(self._answered[key], addr)
            return
        self.on_message("rx", msg)

        if mtype == HEARTBEAT_REQ:
            self.heartbeats += 1
            self._answer(addr, msg, P.PFCPHeartbeatResponse(
                IE_list=[P.IE_RecoveryTimeStamp(timestamp=self.recovery)]))
        elif mtype == SESSION_REPORT_REQ:
            self._session_report(msg, addr)
        else:
            log.warning("unexpected request from the UPF: %s", msg.summary())

    def _session_report(self, msg, addr):
        cp_seid = int(msg.seid)
        reports = usage_reports(msg.payload, "report", cp_seid)
        with self.reports_cond:
            policy = self.report_policy
            if policy.refuse > 0:
                policy.refuse -= 1
                cause = policy.cause
            else:
                cause = CAUSE_ACCEPTED
            for r in reports:
                r.cause_sent = cause
            self.reports.extend(reports)
            self.reports_cond.notify_all()
        up_seid = self.up_seids.get(cp_seid, 0)
        self._answer(addr, msg, P.PFCPSessionReportResponse(
            IE_list=[P.IE_Cause(cause=cause)]), seid=up_seid)

    def add_reports(self, reports: list[UsageReport]):
        with self.reports_cond:
            self.reports.extend(reports)
            self.reports_cond.notify_all()

    # --- association -------------------------------------------------------

    def node_id(self):
        return P.IE_NodeId(id_type=0, ipv4=self.node_ip)

    def associate(self):
        resp = self.request(P.PFCPAssociationSetupRequest(IE_list=[
            self.node_id(), P.IE_RecoveryTimeStamp(timestamp=self.recovery)]))
        if cause_of(resp) != CAUSE_ACCEPTED:
            raise PFCPError(f"association refused, cause {cause_of(resp)}")
        return resp

    def release(self):
        return self.request(P.PFCPAssociationReleaseRequest(IE_list=[self.node_id()]))
