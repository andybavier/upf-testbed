# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
"""Gate counters of the UPF's BESS pipeline, read over its gRPC API.

BESS attaches its Track hook to every output gate by default, so each QoS
module's gates count the packets they pass: on the QER lookups, gate 5 is the
control plane's closed gate and gate 7 the quota's (omec-project/upf#1424).
Reading module info doesn't touch the FlowMeasure buffers that a /metrics
scrape flips.

The Python protobufs come from the UPF checkout's ptf/lib (`make py-pb`).
"""

from __future__ import annotations

QOS_MODULES = ("appQERLookup", "sessionQERLookup")


class Bess:
    def __init__(self, addr: str):
        import bess_msg_pb2
        import grpc
        import service_pb2_grpc

        self._msg = bess_msg_pb2
        self.channel = grpc.insecure_channel(addr)
        self.stub = service_pb2_grpc.BESSControlStub(self.channel)

    def gates(self, module: str) -> dict[int, int]:
        """Packets each output gate of a module has passed."""
        resp = self.stub.GetModuleInfo(self._msg.GetModuleInfoRequest(name=module), timeout=5)
        if resp.error.code:
            raise RuntimeError(f"GetModuleInfo {module}: {resp.error.errmsg}")
        return {int(g.ogate): int(g.pkts) for g in resp.ogates}

    def snapshot(self, modules=QOS_MODULES) -> dict[str, dict[int, int]]:
        return {m: self.gates(m) for m in modules}

    def close(self):
        self.channel.close()
