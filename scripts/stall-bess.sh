#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
#
# stall-bess.sh [--for SECONDS] OFFSET...
#
# On the upf node: wait for pfcpiface's next Session Establishment, then pause
# the bess container for SECONDS (default 10) at each OFFSET seconds after it,
# so the datapath writes of whatever the control plane sends meanwhile don't
# finish. The harness's stall-recovery scenario gives its offsets. Times are
# taken on this node, so no clock has to agree with the trex node's.

set -euo pipefail
source "$(dirname "$0")/lib.sh"
require_root

DURATION=10
if [[ "${1:-}" == --for ]]; then
	DURATION="$2"
	shift 2
fi
(($#)) || die "usage: stall-bess.sh [--for SECONDS] OFFSET..."

# Always leave BESS running, however this script ends.
trap 'docker unpause bess > /dev/null 2>&1 || true' EXIT

log "Waiting for the next Session Establishment"
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
until grep -q "Establishment response" <<< "$(docker logs --since "$since" bess-pfcp 2>&1)"; do
	sleep 0.2
done
t0="$(date +%s.%N)"
log "Session established; pauses at +${*// /s, +}s for ${DURATION}s each"

for offset in "$@"; do
	now="$(date +%s.%N)"
	wait_s="$(echo "$t0 + $offset - $now" | bc)"
	if (($(echo "$wait_s > 0" | bc))); then
		sleep "$wait_s"
	else
		log "WARNING: already past +${offset}s"
	fi
	docker pause bess > /dev/null
	log "Paused bess at +$(echo "$(date +%s.%N) - $t0" | bc | cut -c1-5)s"
	sleep "$DURATION"
	docker unpause bess > /dev/null
	log "Unpaused bess at +$(echo "$(date +%s.%N) - $t0" | bc | cut -c1-5)s"
done
