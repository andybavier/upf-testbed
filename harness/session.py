# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
"""PFCP sessions from a scenario's rule specs.

A session is one UE: an uplink PDR matched by the UPF's N3 TEID, a downlink
PDR matched by the UE address, their FARs, and whatever QERs and URRs the
scenario gives. See docs/harness.md for the spec format.
"""

from __future__ import annotations

import copy
import itertools
from dataclasses import dataclass, field

from scapy.contrib import pfcp as P

from .units import duration_s, rate_kbps, size_bytes

IFACE_ACCESS, IFACE_CORE = 0, 1
GATE_OPEN, GATE_CLOSED = 0, 1
UL_FAR, DL_FAR = 1, 2

# Reporting Triggers flags, by the names TS 29.244 clause 8.2.19 gives them.
REPORTING_TRIGGERS = {
    "perio": "periodic_reporting",
    "volth": "volume_threshold",
    "timth": "time_threshold",
    "quhti": "quota_holding_time",
    "start": "start_of_traffic",
    "stopt": "stop_of_traffic",
    "droth": "dropped_dl_traffic_threshold",
    "liusa": "linked_usage_reporting",
    "volqu": "volume_quota",
    "timqu": "time_quota",
    "envcl": "envelope_closure",
    "macar": "mac_addresses_reporting",
    "eveth": "event_threshold",
    "evequ": "event_quota",
}

_cp_seids = itertools.count(0x1000)


class SpecError(ValueError):
    pass


@dataclass
class Addresses:
    """The testbed's addressing, from upf.sh and the PTF tests."""

    n3_ip: str = "198.18.0.1"
    gnb_ip: str = "11.1.1.129"
    pdn_ip: str = "6.6.6.6"
    cp_ip: str = "10.10.0.1"  # our F-SEID address; the UPF only echoes it


def _gate(value) -> int:
    if value in ("open", 0, None):
        return GATE_OPEN
    if value in ("closed", 1):
        return GATE_CLOSED
    raise SpecError(f"gate must be open or closed, not {value!r}")


def _volume(cls, value):
    """A Volume Quota or Threshold IE from a size or {total, ul, dl}."""
    if not isinstance(value, dict):
        value = {"total": value}
    unknown = set(value) - {"total", "ul", "dl"}
    if unknown:
        raise SpecError(f"unknown volume fields {sorted(unknown)}")
    ie = cls()
    if "total" in value:
        ie.TOVOL, ie.total = 1, size_bytes(value["total"])
    if "ul" in value:
        ie.ULVOL, ie.uplink = 1, size_bytes(value["ul"])
    if "dl" in value:
        ie.DLVOL, ie.downlink = 1, size_bytes(value["dl"])
    return ie


def _check_keys(kind, spec, allowed):
    unknown = set(spec) - set(allowed)
    if unknown:
        raise SpecError(f"{kind} {spec.get('id')}: unknown fields {sorted(unknown)}")


QER_KEYS = {"id", "gate", "ul_gate", "dl_gate", "mbr", "ul_mbr", "dl_mbr",
            "gbr", "ul_gbr", "dl_gbr", "qfi"}
URR_KEYS = {"id", "measure", "triggers", "volume_quota", "volume_threshold",
            "period", "time_threshold"}
PDR_KEYS = {"id", "dir", "precedence", "far", "qers", "urrs", "sdf"}
FAR_KEYS = {"id", "dir", "action"}


def qer_ies(spec) -> list:
    _check_keys("QER", spec, QER_KEYS)
    ies = [P.IE_QER_Id(id=spec["id"])]
    ul = _gate(spec.get("ul_gate", spec.get("gate")))
    dl = _gate(spec.get("dl_gate", spec.get("gate")))
    ies.append(P.IE_GateStatus(ul=ul, dl=dl))
    ul_mbr = spec.get("ul_mbr", spec.get("mbr"))
    dl_mbr = spec.get("dl_mbr", spec.get("mbr"))
    if ul_mbr is not None or dl_mbr is not None:
        ies.append(P.IE_MBR(ul=rate_kbps(ul_mbr or 0), dl=rate_kbps(dl_mbr or 0)))
    ul_gbr = spec.get("ul_gbr", spec.get("gbr"))
    dl_gbr = spec.get("dl_gbr", spec.get("gbr"))
    if ul_gbr is not None or dl_gbr is not None:
        ies.append(P.IE_GBR(ul=rate_kbps(ul_gbr or 0), dl=rate_kbps(dl_gbr or 0)))
    ies.append(P.IE_QFI(QFI=spec.get("qfi", 9)))
    return ies


def urr_ies(spec, update=False) -> list:
    """A URR's IEs. For an update, only the fields the spec gives: an Update
    URR that carries a Volume Quota grants a new quota, so leaving it out
    must not send it again."""
    _check_keys("URR", spec, URR_KEYS)
    ies = [P.IE_URR_Id(id=spec["id"])]
    if "measure" in spec or not update:
        methods = {m.lower() for m in spec.get("measure", ["volum"])}
        unknown = methods - {"volum", "durat", "event"}
        if unknown:
            raise SpecError(f"URR {spec['id']}: unknown measurement methods {sorted(unknown)}")
        ies.append(P.IE_MeasurementMethod(
            VOLUM=int("volum" in methods), DURAT=int("durat" in methods),
            EVENT=int("event" in methods)))
    if "triggers" in spec or not update:
        rt = P.IE_ReportingTriggers()
        for t in spec.get("triggers", []):
            name = REPORTING_TRIGGERS.get(t.lower())
            if name is None:
                raise SpecError(f"URR {spec['id']}: unknown reporting trigger {t!r}")
            setattr(rt, name, 1)
        ies.append(rt)
    if "period" in spec:
        ies.append(P.IE_MeasurementPeriod(period=int(duration_s(spec["period"]))))
    if "volume_threshold" in spec:
        ies.append(_volume(P.IE_VolumeThreshold, spec["volume_threshold"]))
    if "volume_quota" in spec:
        ies.append(_volume(P.IE_VolumeQuota, spec["volume_quota"]))
    if "time_threshold" in spec:
        ies.append(P.IE_TimeThreshold(threshold=int(duration_s(spec["time_threshold"]))))
    return ies


def far_ies(spec, session: "Session", addrs: Addresses, update=False) -> list:
    _check_keys("FAR", spec, FAR_KEYS)
    action = spec.get("action", "forward")
    if action not in ("forward", "drop"):
        raise SpecError(f"FAR {spec['id']}: action must be forward or drop")
    ies = [P.IE_FAR_Id(id=spec["id"]),
           P.IE_ApplyAction(FORW=int(action == "forward"), DROP=int(action == "drop"))]
    if action == "forward":
        if spec["dir"] == "ul":
            fwd = [P.IE_DestinationInterface(interface=IFACE_CORE)]
        else:
            fwd = [P.IE_DestinationInterface(interface=IFACE_ACCESS),
                   P.IE_OuterHeaderCreation(GTPUUDPIPV4=1, TEID=session.dl_teid,
                                            ipv4=addrs.gnb_ip)]
        cls = P.IE_UpdateForwardingParameters if update else P.IE_ForwardingParameters
        ies.append(cls(IE_list=fwd))
    return ies


def pdr_ies(spec, session: "Session", addrs: Addresses) -> list:
    _check_keys("PDR", spec, PDR_KEYS)
    ul = spec["dir"] == "ul"
    pdi = [P.IE_SourceInterface(interface=IFACE_ACCESS if ul else IFACE_CORE)]
    if ul:
        pdi.append(P.IE_FTEID(V4=1, TEID=session.ul_teid, ipv4=addrs.n3_ip))
    pdi.append(P.IE_UE_IP_Address(V4=1, SD=int(not ul), ipv4=session.ue_ip))
    if spec.get("sdf"):
        desc = spec["sdf"].encode()
        pdi.append(P.IE_SDF_Filter(FD=1, flow_description_length=len(desc),
                                   flow_description=desc))
    ies = [P.IE_PDR_Id(id=spec["id"]),
           P.IE_Precedence(precedence=spec.get("precedence", 100)),
           P.IE_PDI(IE_list=pdi)]
    if ul:
        ies.append(P.IE_OuterHeaderRemoval(header=0))
    ies.append(P.IE_FAR_Id(id=spec.get("far", UL_FAR if ul else DL_FAR)))
    ies += [P.IE_QER_Id(id=q) for q in spec.get("qers", [])]
    ies += [P.IE_URR_Id(id=u) for u in spec.get("urrs", [])]
    return ies


@dataclass
class Session:
    """One UE's PFCP session and the rules it holds.

    PDRs, FARs and QERs are kept as the UPF should hold them, so an update can
    send the whole rule, as pfcpiface replaces it. A URR update sends only the
    fields given.
    """

    name: str
    ue_ip: str
    ul_teid: int
    dl_teid: int
    pdrs: dict[int, dict] = field(default_factory=dict)
    fars: dict[int, dict] = field(default_factory=dict)
    qers: dict[int, dict] = field(default_factory=dict)
    urrs: dict[int, dict] = field(default_factory=dict)
    cp_seid: int = field(default_factory=lambda: next(_cp_seids))
    up_seid: int | None = None

    @classmethod
    def from_spec(cls, name, spec) -> "Session":
        _check_keys(f"session {name}", spec,
                    {"ue_ip", "ul_teid", "dl_teid", "pdrs", "fars", "qers", "urrs"})
        s = cls(name=name, ue_ip=spec["ue_ip"],
                ul_teid=int(spec.get("ul_teid", 0x1000)),
                dl_teid=int(spec.get("dl_teid", 0x2000)))
        s.qers = {q["id"]: dict(q) for q in spec.get("qers", [])}
        s.urrs = {u["id"]: dict(u) for u in spec.get("urrs", [])}
        pdrs = spec.get("pdrs") or [
            {"id": 1, "dir": "ul"}, {"id": 2, "dir": "dl"}]
        for p in pdrs:
            p = dict(p)
            p.setdefault("qers", list(s.qers))
            p.setdefault("urrs", list(s.urrs))
            s.pdrs[p["id"]] = p
        fars = spec.get("fars") or [{"id": UL_FAR, "dir": "ul"}, {"id": DL_FAR, "dir": "dl"}]
        s.fars = {f["id"]: dict(f) for f in fars}
        for p in s.pdrs.values():
            if p.get("dir") not in ("ul", "dl"):
                raise SpecError(f"session {name} PDR {p['id']}: dir must be ul or dl")
        return s

    def establishment(self, client, addrs: Addresses):
        ies = [client.node_id(), P.IE_FSEID(v4=1, seid=self.cp_seid, ipv4=addrs.cp_ip)]
        ies += [P.IE_CreatePDR(IE_list=pdr_ies(p, self, addrs)) for p in self.pdrs.values()]
        ies += [P.IE_CreateFAR(IE_list=far_ies(f, self, addrs)) for f in self.fars.values()]
        ies += [P.IE_CreateQER(IE_list=qer_ies(q)) for q in self.qers.values()]
        ies += [P.IE_CreateURR(IE_list=urr_ies(u)) for u in self.urrs.values()]
        return P.PFCPSessionEstablishmentRequest(IE_list=ies)

    def modification(self, changes: dict, addrs: Addresses):
        """A Session Modification Request from a step's changes, applied to
        the session's rules: create_<rule>, update_<rule> (a list of specs)
        and remove_<rule> (a list of IDs), for pdr, far, qer and urr."""
        allowed = {f"{op}_{r}" for op in ("create", "update", "remove")
                   for r in ("pdr", "far", "qer", "urr")}
        unknown = set(changes) - allowed
        if unknown:
            raise SpecError(f"unknown modification fields {sorted(unknown)}")
        new = copy.deepcopy(self)
        ies = []
        for spec in changes.get("create_far", []):
            new.fars[spec["id"]] = dict(spec)
            ies.append(P.IE_CreateFAR(IE_list=far_ies(spec, new, addrs)))
        for spec in changes.get("create_qer", []):
            new.qers[spec["id"]] = dict(spec)
            ies.append(P.IE_CreateQER(IE_list=qer_ies(spec)))
        for spec in changes.get("create_urr", []):
            new.urrs[spec["id"]] = dict(spec)
            ies.append(P.IE_CreateURR(IE_list=urr_ies(spec)))
        for spec in changes.get("create_pdr", []):
            new.pdrs[spec["id"]] = dict(spec)
            ies.append(P.IE_CreatePDR(IE_list=pdr_ies(spec, new, addrs)))
        for spec in changes.get("update_pdr", []):
            merged = {**new.pdrs.get(spec["id"], {}), **spec}
            new.pdrs[spec["id"]] = merged
            ies.append(P.IE_UpdatePDR(IE_list=pdr_ies(merged, new, addrs)))
        for spec in changes.get("update_far", []):
            merged = {**new.fars.get(spec["id"], {}), **spec}
            new.fars[spec["id"]] = merged
            ies.append(P.IE_UpdateFAR(IE_list=far_ies(merged, new, addrs, update=True)))
        for spec in changes.get("update_qer", []):
            merged = {**new.qers.get(spec["id"], {}), **spec}
            new.qers[spec["id"]] = merged
            ies.append(P.IE_UpdateQER(IE_list=qer_ies(merged)))
        for spec in changes.get("update_urr", []):
            new.urrs[spec["id"]] = {**new.urrs.get(spec["id"], {}), **spec}
            ies.append(P.IE_UpdateURR(IE_list=urr_ies(spec, update=True)))
        for kind, table, cls, id_cls in (
                ("pdr", new.pdrs, P.IE_RemovePDR, P.IE_PDR_Id),
                ("far", new.fars, P.IE_RemoveFAR, P.IE_FAR_Id),
                ("qer", new.qers, P.IE_RemoveQER, P.IE_QER_Id),
                ("urr", new.urrs, P.IE_RemoveURR, P.IE_URR_Id)):
            for rid in changes.get(f"remove_{kind}", []):
                table.pop(rid, None)
                ies.append(cls(IE_list=[id_cls(id=rid)]))
        return P.PFCPSessionModificationRequest(IE_list=ies), new
