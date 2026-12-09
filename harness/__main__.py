# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
"""python3 -m harness run|check SCENARIO...

  run    runs each scenario against the UPF and writes events.jsonl and
         summary.json for it under --out
  check  builds every message of each scenario without sending any, to catch
         spec errors before a reservation
"""

from __future__ import annotations

import argparse
import logging
import socket
import sys
import time
from pathlib import Path

from . import pfcp
from .runner import Runner, load
from .session import Addresses, Session


def read_env(path) -> dict[str, str]:
    env = {}
    for line in Path(path).read_text().splitlines():
        key, _, value = line.strip().partition("=")
        if key and not key.startswith("#"):
            env[key] = value.strip().strip('"')
    return env


def local_ip_towards(ip: str) -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((ip, pfcp.PFCP_PORT))
        return s.getsockname()[0]


def check(paths) -> int:
    """Builds each scenario's messages offline."""

    class _Client:
        def node_id(self):
            return pfcp.P.IE_NodeId(id_type=0, ipv4="192.0.2.1")

    addrs, bad = Addresses(), 0
    for path in paths:
        try:
            sc = load(path)
            sessions = {n: Session.from_spec(n, s) for n, s in (sc.get("sessions") or {}).items()}
            for s in sessions.values():
                bytes(pfcp.P.PFCP(version=1, S=1, seq=1) / s.establishment(_Client(), addrs))
            for n, spec in (sc.get("streams") or {}).items():
                if spec.get("session") not in sessions:
                    raise ValueError(f"stream {n}: no session {spec.get('session')!r}")
            for step in sc.get("steps", []):
                (kind, arg), = step.items()
                if kind == "modify":
                    arg = dict(arg)
                    name = arg.pop("session")
                    arg.pop("expect_cause", None)
                    arg.pop("retransmit", None)
                    body, sessions[name] = sessions[name].modification(arg, addrs)
                    bytes(pfcp.P.PFCP(version=1, S=1, seq=1) / body)
                elif kind in ("start", "stop") and arg != "all":
                    for n in arg if isinstance(arg, list) else [arg]:
                        if n not in (sc.get("streams") or {}):
                            raise ValueError(f"{kind}: no stream {n!r}")
            print(f"ok    {path}")
        except Exception as e:  # noqa: BLE001
            bad += 1
            print(f"ERROR {path}: {e}")
    return 1 if bad else 0


def run(args) -> int:
    addrs = Addresses(n3_ip=args.n3_ip, gnb_ip=args.gnb_ip, pdn_ip=args.pdn_ip)
    node_ip = args.node_ip or local_ip_towards(args.upf_ip)
    addrs.cp_ip = node_ip
    traffic = bess = None
    if not args.no_traffic:
        from .traffic import Macs, Traffic

        env = read_env(args.ports_env)
        macs = Macs(trex_access=env["PORT0_MAC"], trex_core=env["PORT1_MAC"],
                    upf_access=env["PORT0_PEER_MAC"], upf_core=env["PORT1_PEER_MAC"])
        traffic = Traffic(args.trex, macs, addrs)
    if not args.no_bess:
        from .bess import Bess

        bess = Bess(args.bess or f"{args.upf_ip}:10514")

    failed = []
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    for path in args.scenarios:
        scenario = load(path)
        out = Path(args.out) / f"{stamp}-{scenario['name']}"
        client = pfcp.PFCPClient(args.upf_ip, node_ip, local_port=args.local_port)
        runner = None
        try:
            runner = Runner(scenario, client, out, addrs, traffic=traffic, bess=bess)
            client.associate()
            ok = runner.run()
            try:
                client.release()
            except pfcp.PFCPError as e:
                logging.warning("association release: %s", e)
        finally:
            if runner is not None:
                runner.close()
            client.close()
        logging.info("%s %s; results in %s", "PASSED" if ok else "FAILED", scenario["name"], out)
        if not ok:
            failed.append(scenario["name"])
    if traffic:
        traffic.close()
    if bess:
        bess.close()
    if failed:
        logging.error("failed: %s", ", ".join(failed))
    return 1 if failed else 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python3 -m harness", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="build each scenario's messages without sending them")
    c.add_argument("scenarios", nargs="+")
    r = sub.add_parser("run", help="run scenarios against the UPF")
    r.add_argument("scenarios", nargs="+")
    r.add_argument("--upf-ip", required=True, help="the UPF's N4 address")
    r.add_argument("--node-ip", help="our Node ID (default: the address that reaches the UPF)")
    r.add_argument("--local-port", type=int, default=pfcp.PFCP_PORT)
    r.add_argument("--bess", help="BESS gRPC address (default: UPF_IP:10514)")
    r.add_argument("--trex", default="127.0.0.1", help="TRex server")
    r.add_argument("--ports-env", default="/var/lib/upf-testbed/ports.env")
    r.add_argument("--out", default="results", help="results directory")
    r.add_argument("--n3-ip", default=Addresses.n3_ip)
    r.add_argument("--gnb-ip", default=Addresses.gnb_ip)
    r.add_argument("--pdn-ip", default=Addresses.pdn_ip)
    r.add_argument("--no-traffic", action="store_true", help="PFCP only: skip TRex")
    r.add_argument("--no-bess", action="store_true", help="don't read BESS gate counters")
    r.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if getattr(args, "verbose", False) else logging.INFO,
                        format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    return check(args.scenarios) if args.cmd == "check" else run(args)


if __name__ == "__main__":
    sys.exit(main())
