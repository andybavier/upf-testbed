# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
"""Sizes, rates and durations as scenarios write them: 10MB, 100Mbps, 500ms.
Decimal prefixes throughout, as PFCP and TRex count them."""

from __future__ import annotations

import re

_PREFIX = {"": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
_NUM = r"\s*([0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)\s*"


def _parse(value, units: dict[str, float], what: str) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = re.fullmatch(_NUM + r"([kKMGT]?)([A-Za-z/]*)\s*", str(value))
    if m and m.group(3) in units:
        return float(m.group(1)) * _PREFIX[m.group(2)] * units[m.group(3)]
    raise ValueError(f"not a {what}: {value!r}")


def size_bytes(value) -> int:
    """10MB, 1.5GB, 64B or a number of bytes."""
    return int(_parse(value, {"B": 1, "": 1}, "size"))


def rate_bps(value) -> float:
    """100Mbps, 1Gbps or a number of bits per second."""
    return _parse(value, {"bps": 1, "": 1}, "rate")


def rate_kbps(value) -> int:
    """A rate in the kilobits per second that the MBR and GBR IEs carry."""
    return int(rate_bps(value) // 1000)


def duration_s(value) -> float:
    """500ms, 3s, 2min or a number of seconds."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = re.fullmatch(_NUM + r"(ms|s|min|h)\s*", str(value))
    if not m:
        raise ValueError(f"not a duration: {value!r}")
    return float(m.group(1)) * {"ms": 1e-3, "s": 1, "min": 60, "h": 3600}[m.group(2)]
