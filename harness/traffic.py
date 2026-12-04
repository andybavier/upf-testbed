# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
"""Per-session traffic through the UPF from TRex.

Each stream carries TRex's latency signature (STLFlowLatencyStats), which
TRex counts on whichever port receives it, after the UPF has encapsulated
or decapsulated it: that gives per-stream tx and rx counts, as the PTF's
qos_metrics test reads them. TRex port 0 is access (N3), port 1 core (N6).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from .units import rate_bps, size_bytes

log = logging.getLogger(__name__)

ACCESS_PORT, CORE_PORT = 0, 1
GTPU_PORT = 2152


@dataclass
class Macs:
    """MAC addresses at each end of the two links, from ports.env."""

    trex_access: str
    trex_core: str
    upf_access: str
    upf_core: str


@dataclass
class Counters:
    tx_pkts: int = 0
    rx_pkts: int = 0
    tx_bytes: int = 0
    rx_bytes: int = 0

    def __add__(self, o):
        return Counters(self.tx_pkts + o.tx_pkts, self.rx_pkts + o.rx_pkts,
                        self.tx_bytes + o.tx_bytes, self.rx_bytes + o.rx_bytes)

    def __sub__(self, o):
        return Counters(self.tx_pkts - o.tx_pkts, self.rx_pkts - o.rx_pkts,
                        self.tx_bytes - o.tx_bytes, self.rx_bytes - o.rx_bytes)


STREAM_KEYS = {"session", "dir", "pps", "rate", "size", "app_port"}
UE_PORT = 5000


@dataclass
class Stream:
    name: str
    pg_id: int
    port: int
    packet: object
    pps: float | None
    bps_l2: float | None


class Traffic:
    def __init__(self, server: str, macs: Macs, addrs):
        # The TRex client is only in the PTF image; import it here so the rest
        # of the harness runs without it (--no-traffic).
        from trex.stl.api import STLClient

        self.macs, self.addrs = macs, addrs
        self.client = STLClient(server=server)
        self.client.connect()
        self.client.acquire(force=True)
        self.client.reset()
        self.client.clear_stats()
        self.client.set_port_attr(self.client.get_all_ports(), promiscuous=True)
        self.streams: dict[str, Stream] = {}
        self.active: set[str] = set()
        # Counts of streams since removed from TRex, whose own counts went with
        # them, so a stream's counts keep growing across restarts.
        self._base: dict[str, Counters] = {}
        self._loaded: dict[int, set[str]] = {ACCESS_PORT: set(), CORE_PORT: set()}

    def close(self):
        try:
            self.client.stop()
            self.client.reset()
        finally:
            self.client.disconnect()

    def define(self, name: str, spec: dict, session):
        from scapy.contrib.gtp import GTP_U_Header
        from scapy.layers.inet import IP, UDP
        from scapy.layers.l2 import Ether

        unknown = set(spec) - STREAM_KEYS
        if unknown:
            raise ValueError(f"stream {name}: unknown fields {sorted(unknown)}")
        direction = spec.get("dir", "dl")
        size = size_bytes(spec.get("size", 1000))
        # The application's port: what an SDF filter's port matches, in
        # pfcpiface on either side of "to assigned".
        app_port = int(spec.get("app_port", 5001))
        a = self.addrs
        if direction == "dl":
            port = CORE_PORT
            pkt = (Ether(src=self.macs.trex_core, dst=self.macs.upf_core)
                   / IP(src=a.pdn_ip, dst=session.ue_ip)
                   / UDP(sport=app_port, dport=UE_PORT, chksum=0))
        elif direction == "ul":
            port = ACCESS_PORT
            pkt = (Ether(src=self.macs.trex_access, dst=self.macs.upf_access)
                   / IP(src=a.gnb_ip, dst=a.n3_ip)
                   / UDP(sport=GTPU_PORT, dport=GTPU_PORT, chksum=0)
                   / GTP_U_Header(gtp_type=255, teid=session.ul_teid)
                   / IP(src=session.ue_ip, dst=a.pdn_ip)
                   / UDP(sport=UE_PORT, dport=app_port, chksum=0))
        else:
            raise ValueError(f"stream {name}: dir must be ul or dl")
        if len(pkt) > size:
            raise ValueError(f"stream {name}: size {size} is below the headers' {len(pkt)}")
        pkt = pkt / (b"\x00" * (size - len(pkt)))
        if ("pps" in spec) == ("rate" in spec):
            raise ValueError(f"stream {name}: give one of pps and rate")
        self.streams[name] = Stream(
            name=name, pg_id=len(self.streams) + 1, port=port, packet=pkt,
            pps=float(spec["pps"]) if "pps" in spec else None,
            bps_l2=rate_bps(spec["rate"]) if "rate" in spec else None)

    def clear(self):
        """Forgets every stream, for the next scenario."""
        self.stop("all")
        self.streams.clear()
        self._base.clear()

    def _reload(self, port: int):
        """Restarts a port with the active streams that leave from it. TRex
        starts and stops a port's streams together."""
        from trex.stl.api import STLFlowLatencyStats, STLPktBuilder, STLStream, STLTXCont

        if self.client.is_traffic_active(ports=[port]):
            self.client.stop(ports=[port])
        loaded = self._loaded[port]
        if loaded:
            now = self._raw()
            for name in loaded:
                self._base[name] = self._base.get(name, Counters()) + now.get(name, Counters())
            self.client.remove_all_streams(ports=[port])
            loaded.clear()
        want = [s for s in self.streams.values() if s.port == port and s.name in self.active]
        if not want:
            return
        for s in want:
            mode = STLTXCont(pps=s.pps) if s.pps else STLTXCont(bps_L2=s.bps_l2)
            self.client.add_streams(
                STLStream(packet=STLPktBuilder(pkt=s.packet), mode=mode,
                          flow_stats=STLFlowLatencyStats(pg_id=s.pg_id)),
                ports=[port])
            loaded.add(s.name)
        self.client.start(ports=[port], force=True)

    def start(self, names):
        for n in names:
            if n not in self.streams:
                raise ValueError(f"no stream {n!r}")
        self.active |= set(names)
        for port in {self.streams[n].port for n in names}:
            self._reload(port)

    def stop(self, names):
        if names == "all":
            names = list(self.active)
        self.active -= set(names)
        for port in {self.streams[n].port for n in names if n in self.streams}:
            self._reload(port)

    def _raw(self) -> dict[str, Counters]:
        fs = self.client.get_stats().get("flow_stats", {})
        out = {}
        for s in self.streams.values():
            f = fs.get(s.pg_id)
            if f:
                out[s.name] = Counters(
                    f["tx_pkts"]["total"], f["rx_pkts"]["total"],
                    f["tx_bytes"]["total"], f["rx_bytes"]["total"])
        return out

    def counters(self) -> dict[str, Counters]:
        """Each stream's counts since the run began."""
        raw = self._raw()
        loaded = set().union(*self._loaded.values())
        return {n: self._base.get(n, Counters()) + (raw.get(n, Counters()) if n in loaded else Counters())
                for n in self.streams}
