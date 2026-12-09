#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Write the UPF config for this testbed from a UPF checkout's conf/upf.jsonc.

Applies what the PTF README asks for (DPDK mode, `measure_flow`, N3 named
`access` and N6 named `core`) and drops the example PFCP peers: the PTF tests
program BESS directly, and the harness associates from the trex node itself.
`--usage-reporting` turns on URR usage reporting for the harness's quota
scenarios. `--gtpu-path-monitoring` turns on GTP-U path monitoring in both
BESS and pfcpiface. `--table-size NAME=N` overrides one of `table_sizes`, for runs with
more sessions than the example config's.
"""

from __future__ import annotations

import argparse
import json


def strip_comments(text: str) -> str:
    """Remove // and /* */ comments outside strings."""
    out, i, in_string = [], 0, False
    while i < len(text):
        c = text[i]
        if in_string:
            out.append(c)
            if c == "\\":
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_string = False
        elif c == '"':
            in_string = True
            out.append(c)
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                break
            continue
        elif text.startswith("/*", i):
            i = text.index("*/", i) + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", help="the checkout's conf/upf.jsonc")
    parser.add_argument("out")
    parser.add_argument("--usage-reporting", action="store_true",
                        help="set enable_usage_reporting (needs a UPF with #1407)")
    parser.add_argument("--urr-poll-interval", help="urr_poll_interval, e.g. 1s")
    parser.add_argument("--heartbeats", action="store_true",
                        help="have the UPF send PFCP heartbeats (enable_hbTimer)")
    parser.add_argument("--gtpu-path-monitoring", action="store_true",
                        help="set enable_gtpu_path_monitoring (BESS and pfcpiface)")
    parser.add_argument("--table-size", action="append", default=[], metavar="NAME=N",
                        help="set table_sizes.NAME, e.g. pdrLookup=100000 (repeatable)")
    args = parser.parse_args()

    with open(args.src) as f:
        config = json.loads(strip_comments(f.read()))
    config["mode"] = "dpdk"
    config["measure_flow"] = True
    config["access"]["ifname"] = "access"
    config["core"]["ifname"] = "core"
    config["workers"] = 1
    config.setdefault("cpiface", {})["peers"] = []
    if args.usage_reporting:
        config["enable_usage_reporting"] = True
    if args.urr_poll_interval:
        config["urr_poll_interval"] = args.urr_poll_interval
    if args.heartbeats:
        config["enable_hbTimer"] = True
    if args.gtpu_path_monitoring:
        config["enable_gtpu_path_monitoring"] = True
    sizes = config.setdefault("table_sizes", {})
    for item in args.table_size:
        name, _, size = item.partition("=")
        if name not in sizes or not size.isdigit():
            parser.error(f"--table-size {item}: expected one of {', '.join(sizes)}=N")
        sizes[name] = int(size)

    with open(args.out, "w") as f:
        json.dump(config, f, indent=4)
        f.write("\n")


if __name__ == "__main__":
    main()
