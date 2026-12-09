# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
"""Offline tests of the harness: run with `python3 -m unittest discover tests`
from the repository root, with scapy and PyYAML installed."""

from __future__ import annotations

import glob
import socket
import threading
import unittest

from scapy.contrib import pfcp as P

from harness import pfcp
from harness.__main__ import check
from harness.session import Addresses, Session, SpecError
from harness.units import duration_s, rate_kbps, size_bytes


class FakeUPF:
    """A UDP socket that plays the UPF's side of a few exchanges."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(2)

    def send(self, msg, to):
        self.sock.sendto(bytes(msg), to)

    def recv(self):
        data, _ = self.sock.recvfrom(65535)
        return P.PFCP(data)


def report_request(seq, cp_seid, urr_id, seqn, volqu=True, total=None):
    ies = [P.IE_URR_Id(id=urr_id), P.IE_UR_SEQN(number=seqn),
           P.IE_UsageReportTrigger(VOLQU=int(volqu), PERIO=int(not volqu))]
    if total is not None:
        ies.append(P.IE_VolumeMeasurement(TOVOL=1, total=total))
    return (P.PFCP(version=1, S=1, seid=cp_seid, seq=seq)
            / P.PFCPSessionReportRequest(IE_list=[P.IE_ReportType(USAR=1),
                                                  P.IE_UsageReport_SRR(IE_list=ies)]))


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.upf = FakeUPF()
        self.client = pfcp.PFCPClient("127.0.0.1", "127.0.0.1", local_port=0)
        self.client.upf = self.upf.sock.getsockname()
        self.client_addr = ("127.0.0.1", self.client.sock.getsockname()[1])

    def tearDown(self):
        self.client.close()
        self.upf.sock.close()

    def test_answers_heartbeat(self):
        self.upf.send(P.PFCP(version=1, S=0, seq=7) / P.PFCPHeartbeatRequest(
            IE_list=[P.IE_RecoveryTimeStamp(timestamp=1)]), self.client_addr)
        resp = self.upf.recv()
        self.assertEqual(resp.message_type, pfcp.HEARTBEAT_RESP)
        self.assertEqual(resp.seq, 7)
        self.assertEqual(self.client.heartbeats, 1)

    def test_records_and_refuses_reports(self):
        self.client.up_seids[0x1000] = 0x99
        self.client.report_policy = pfcp.ReportPolicy(refuse=1, cause=64)
        self.upf.send(report_request(1, 0x1000, 3, 0, total=31_000_000), self.client_addr)
        first = self.upf.recv()
        self.upf.send(report_request(2, 0x1000, 3, 1), self.client_addr)
        second = self.upf.recv()
        self.assertEqual(first.message_type, pfcp.SESSION_REPORT_RESP)
        self.assertEqual(first.seid, 0x99)
        self.assertEqual(pfcp.cause_of(first.payload), 64)
        self.assertEqual(pfcp.cause_of(second.payload), pfcp.CAUSE_ACCEPTED)
        r = self.client.reports
        self.assertEqual([x.seqn for x in r], [0, 1])
        self.assertEqual(r[0].urr_id, 3)
        self.assertEqual(r[0].triggers, {"VOLQU"})
        self.assertEqual(r[0].total, 31_000_000)
        self.assertEqual(r[0].cause_sent, 64)

    def test_retransmitted_report_gets_same_answer_once(self):
        self.client.report_policy = pfcp.ReportPolicy(refuse=1)
        req = report_request(5, 0x1000, 1, 0)
        self.upf.send(req, self.client_addr)
        a = self.upf.recv()
        self.upf.send(req, self.client_addr)
        b = self.upf.recv()
        self.assertEqual(bytes(a), bytes(b))
        self.assertEqual(len(self.client.reports), 1)

    def test_request_retransmits_until_answered(self):
        self.client.t1 = 0.2
        result = {}

        def answer():
            first = self.upf.recv()
            second = self.upf.recv()  # the retransmission
            result["same_seq"] = first.seq == second.seq
            self.upf.send(P.PFCP(version=1, S=0, seq=second.seq)
                          / P.PFCPAssociationSetupResponse(
                              IE_list=[P.IE_Cause(cause=1)]), self.client_addr)

        t = threading.Thread(target=answer)
        t.start()
        self.client.associate()
        t.join()
        self.assertTrue(result["same_seq"])

    def _answer_twice(self, causes):
        """Answers a request and its retransmission with the given causes."""
        def answer():
            for cause in causes:
                req = self.upf.recv()
                self.upf.send(P.PFCP(version=1, S=0, seq=req.seq)
                              / P.PFCPAssociationSetupResponse(
                                  IE_list=[P.IE_Cause(cause=cause)]), self.client_addr)

        t = threading.Thread(target=answer)
        t.start()
        return t

    def test_retransmission_answered_the_same(self):
        t = self._answer_twice([1, 1])
        first, second = self.client.request_retransmitted(
            P.PFCPAssociationSetupRequest(IE_list=[self.client.node_id()]))
        t.join()
        self.assertEqual(first, second)
        self.assertEqual(self.client.differing_responses(), {})

    def test_retransmission_answered_differently(self):
        t = self._answer_twice([1, 73])
        first, second = self.client.request_retransmitted(
            P.PFCPAssociationSetupRequest(IE_list=[self.client.node_id()]))
        t.join()
        self.assertEqual(pfcp.cause_of(P.PFCP(first).payload), 1)
        self.assertEqual(pfcp.cause_of(P.PFCP(second).payload), 73)
        self.assertEqual(list(self.client.differing_responses()), [P.PFCP(first).seq])

    def test_request_gives_up(self):
        self.client.t1, self.client.n1 = 0.05, 1
        with self.assertRaises(pfcp.PFCPError):
            self.client.associate()


class _Node:
    def node_id(self):
        return P.IE_NodeId(id_type=0, ipv4="192.0.2.1")


def ies_of(msg, cls):
    return [i for i in msg.IE_list if isinstance(i, cls)]


class SessionTest(unittest.TestCase):
    def roundtrip(self, body):
        return P.PFCP(bytes(P.PFCP(version=1, S=1, seq=1) / body)).payload

    def test_default_rules(self):
        s = Session.from_spec("ue", {
            "ue_ip": "16.0.0.1", "ul_teid": 0x10, "dl_teid": 0x20,
            "qers": [{"id": 1, "mbr": "1Gbps"}],
            "urrs": [{"id": 1, "triggers": ["volqu"], "volume_quota": "30MB"}]})
        est = self.roundtrip(s.establishment(_Node(), Addresses()))
        pdrs = ies_of(est, P.IE_CreatePDR)
        self.assertEqual(len(pdrs), 2)
        ul = pdrs[0].IE_list
        pdi = next(i for i in ul if isinstance(i, P.IE_PDI)).IE_list
        self.assertEqual(next(i for i in pdi if isinstance(i, P.IE_FTEID)).TEID, 0x10)
        self.assertEqual([i.id for i in ul if isinstance(i, P.IE_QER_Id)], [1])
        self.assertEqual([i.id for i in ul if isinstance(i, P.IE_URR_Id)], [1])
        urr = ies_of(est, P.IE_CreateURR)[0].IE_list
        quota = next(i for i in urr if isinstance(i, P.IE_VolumeQuota))
        self.assertEqual((quota.TOVOL, quota.total), (1, 30_000_000))
        rt = next(i for i in urr if isinstance(i, P.IE_ReportingTriggers))
        self.assertEqual(rt.volume_quota, 1)
        far = ies_of(est, P.IE_CreateFAR)[1].IE_list
        fp = next(i for i in far if isinstance(i, P.IE_ForwardingParameters)).IE_list
        ohc = next(i for i in fp if isinstance(i, P.IE_OuterHeaderCreation))
        self.assertEqual((ohc.TEID, ohc.ipv4), (0x20, "11.1.1.129"))

    def test_update_urr_sends_only_given_fields(self):
        s = Session.from_spec("ue", {"ue_ip": "16.0.0.1",
                                     "urrs": [{"id": 1, "triggers": ["volqu"], "volume_quota": 1}]})
        body, new = s.modification({"update_urr": [{"id": 1, "volume_quota": "5MB"}]}, Addresses())
        upd = ies_of(self.roundtrip(body), P.IE_UpdateURR)[0].IE_list
        self.assertEqual([type(i).__name__ for i in upd], ["IE_URR_Id", "IE_VolumeQuota"])
        self.assertEqual(new.urrs[1]["volume_quota"], "5MB")
        self.assertEqual(s.urrs[1]["volume_quota"], 1)  # the original is untouched

    def test_update_pdr_sends_whole_rule(self):
        s = Session.from_spec("ue", {"ue_ip": "16.0.0.1", "qers": [{"id": 1}]})
        body, _ = s.modification({"update_pdr": [{"id": 2, "qers": [1, 2]}]}, Addresses())
        upd = ies_of(self.roundtrip(body), P.IE_UpdatePDR)[0].IE_list
        self.assertTrue(any(isinstance(i, P.IE_PDI) for i in upd))
        self.assertEqual([i.id for i in upd if isinstance(i, P.IE_QER_Id)], [1, 2])

    def test_zero_quota_is_encoded(self):
        s = Session.from_spec("ue", {"ue_ip": "16.0.0.1",
                                     "urrs": [{"id": 1, "triggers": ["volqu"], "volume_quota": 0}]})
        urr = ies_of(self.roundtrip(s.establishment(_Node(), Addresses())), P.IE_CreateURR)[0]
        quota = next(i for i in urr.IE_list if isinstance(i, P.IE_VolumeQuota))
        self.assertEqual((quota.TOVOL, quota.total), (1, 0))

    def test_spec_errors(self):
        with self.assertRaises(SpecError):
            Session.from_spec("ue", {"ue_ip": "16.0.0.1", "qers": [{"id": 1, "mrb": 1}]}) \
                .establishment(_Node(), Addresses())
        with self.assertRaises(SpecError):
            Session.from_spec("ue", {"ue_ip": "16.0.0.1",
                                     "urrs": [{"id": 1, "triggers": ["nope"]}]}) \
                .establishment(_Node(), Addresses())
        with self.assertRaises(SpecError):
            Session.from_spec("ue", {"ue_ip": "16.0.0.1"}).modification({"create_xyz": []}, Addresses())


class UnitsTest(unittest.TestCase):
    def test_units(self):
        self.assertEqual(size_bytes("30MB"), 30_000_000)
        self.assertEqual(size_bytes(0), 0)
        self.assertEqual(rate_kbps("1Gbps"), 1_000_000)
        self.assertEqual(rate_kbps("500Mbps"), 500_000)
        self.assertEqual(duration_s("500ms"), 0.5)
        self.assertEqual(duration_s("1.5s"), 1.5)
        with self.assertRaises(ValueError):
            size_bytes("30Mbps")


class ScenariosTest(unittest.TestCase):
    def test_all_scenarios_build(self):
        paths = sorted(glob.glob("scenarios/*/*.yaml"))
        self.assertTrue(paths)
        self.assertEqual(check(paths), 0)


if __name__ == "__main__":
    unittest.main()
