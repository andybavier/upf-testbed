#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
#
# harness.sh [options] SCENARIO...
#
# Run harness scenarios from the trex node against the UPF that upf.sh runs on
# the upf node: the harness associates with its pfcpiface over PFCP, sends
# traffic from TRex and reads BESS's gate counters (docs/harness.md). It runs
# in the PTF image built from the same UPF branch, which carries the TRex
# client, scapy's PFCP layer and the BESS protobufs.

set -euo pipefail
source "$(dirname "$0")/lib.sh"
require_root

UPF_REPO=https://github.com/omec-project/upf
UPF_REF=main
FETCH=1
LABEL=
HARNESS_OPTS=()

usage() {
	cat <<-EOF
		usage: harness.sh [options] SCENARIO...
		  --upf-repo URL   UPF repository the PTF image is built from ($UPF_REPO)
		  --upf-ref REF    its branch or commit ($UPF_REF); use the UPF's
		  --label NAME     results directory name (default: REF, / -> _)
		  --no-fetch       use the checkout as it is
		  --no-traffic     PFCP only; don't start TRex
		  --no-bess        don't read BESS's gate counters
		  -v               log every step's detail
		SCENARIO is a YAML file, such as scenarios/quota/exhaust-regrant.yaml.
	EOF
	exit 1
}

while (($#)); do
	case "$1" in
	--upf-repo) UPF_REPO="$2" && shift ;;
	--upf-ref) UPF_REF="$2" && shift ;;
	--label) LABEL="$2" && shift ;;
	--no-fetch) FETCH=0 ;;
	--no-traffic | --no-bess | -v) HARNESS_OPTS+=("$1") ;;
	-*) usage ;;
	*) break ;;
	esac
	shift
done
(($#)) || usage
[[ "$(hostname -s)" == trex ]] || die "run harness.sh on the trex node, not $(hostname -s)"
load_ports
[[ -n "${PORT0_PEER_MAC:-}" ]] || die "ports.env has no peer MACs; rerun startup.sh"

# Scenarios are read inside the container, from the testbed checkout.
SCENARIOS=()
for s in "$@"; do
	[[ -f "$s" ]] || die "no scenario $s"
	rel="$(realpath --relative-to="$TESTBED_DIR" "$s")"
	[[ "$rel" != ../* ]] || die "$s is outside $TESTBED_DIR"
	SCENARIOS+=("$rel")
done

LABEL="${LABEL:-${UPF_REF//\//_}}"
OUT="$STATE_DIR/results/$LABEL/harness"
mkdir -p "$OUT"

checkout_upf "$UPF_REPO" "$UPF_REF" "$FETCH"
ensure_ptf_image

# The harness drives a TRex server in interactive mode itself, not through the
# daemon ptf.sh uses.
if [[ ! " ${HARNESS_OPTS[*]} " =~ " --no-traffic " ]]; then
	"$TESTBED_DIR/scripts/install-trex.sh"
	(cd "$TREX_DIR" && ./trex_daemon_server stop) > /dev/null 2>&1 || true
	"$TESTBED_DIR/scripts/trex.sh" stop
	"$TESTBED_DIR/scripts/trex.sh" start
	close_trex_ports
fi

upf_ip="$(python3 "$TESTBED_DIR/scripts/manifest.py" ip upf)"
{
	echo "upf: $UPF_REPO $UPF_REF $(git -C "$SRC" rev-parse HEAD)"
	echo "upf address: $upf_ip"
	echo "trex server: $(cat "$TREX_DIR/.testbed-version" 2> /dev/null || echo unknown)"
	echo "testbed: $(git -C "$TESTBED_DIR" rev-parse --short HEAD)$(git -C "$TESTBED_DIR" diff --quiet || echo -dirty)"
	cat "$PORTS_ENV"
} > "$OUT/host-$(date -u +%Y%m%dT%H%M%SZ).txt"

log "Running ${#SCENARIOS[@]} scenario(s) against $upf_ip; results in $OUT"
# Host networking: the UPF answers PFCP to this host's address and port 8805,
# and TRex's API listens on 127.0.0.1. Only the harness package goes on the
# import path, and -P keeps the working directory off it: the repository's
# root holds profile.py, the CloudLab profile, which would shadow the standard
# library's profile module that TRex's client imports through cProfile.
status=0
docker run --rm --network host \
	-v "$TESTBED_DIR:/testbed:ro" \
	-v "$TESTBED_DIR/harness:/harness-lib/harness:ro" \
	-v "$SRC/ptf/lib:/upf-ptf-lib:ro" \
	-v "$PORTS_ENV:/ports.env:ro" \
	-v "$OUT:/out" \
	-w /testbed \
	bess-upf-ptf \
	sh -ec 'PYTHONPATH="/harness-lib:/upf-ptf-lib:${PYTHONPATH}" exec python3 -P -m harness "$@"' harness \
	run --upf-ip "$upf_ip" --ports-env /ports.env --out /out "${HARNESS_OPTS[@]}" "${SCENARIOS[@]}" ||
	status=$?
log "Results are in $OUT"
exit "$status"
