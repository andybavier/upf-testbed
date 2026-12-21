#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Linux Foundation
#
# churn.sh [--interval SECONDS] route|host
#
# On the upf node: change the kernel's routing or neighbor table in the UPF's
# pause namespace every SECONDS (default 1) until stopped, so the route
# controller programs BESS while traffic runs. On SIGINT or SIGTERM it undoes
# its change and prints how many changes it made.
#
#   route: add and remove 10.200.0.0/24 via core's gateway. The gateway's
#          next-hop module already exists, so each change is one IPLookup
#          apply, which pauses BESS's workers.
#   host:  a host on 10.100.0.0/24 on core comes and goes, with a new MAC each
#          time, so each arrival creates and connects a DstMAC module before
#          its /32 is applied.
#
# Used for the apply-under-traffic runs in docs/phase3.md: start it, run
# ptf.sh's linerate baseline from the trex node, stop it.

set -euo pipefail
source "$(dirname "$0")/lib.sh"
require_root

interval=1
while (($#)); do
	case "$1" in
	--interval) interval="$2" && shift ;;
	-*) die "unknown option $1" ;;
	*) break ;;
	esac
	shift
done
mode="${1:-}"
[[ "$mode" == route || "$mode" == host ]] || die "usage: churn.sh [--interval SECONDS] route|host"
[[ -e /var/run/netns/pause ]] || die "no pause namespace; start the UPF with upf.sh first"

ROUTE=10.200.0.0/24
GATEWAY=198.19.0.2
NETWORK=10.100.0.1/24
n=0

cleanup() {
	case "$mode" in
	route) ip -n pause route del "$ROUTE" 2> /dev/null || true ;;
	host)
		ip -n pause neigh flush dev core to 10.100.0.0/24 2> /dev/null || true
		ip -n pause addr del "$NETWORK" dev core 2> /dev/null || true
		;;
	esac
	log "$mode: $n changes"
	exit 0
}
trap cleanup INT TERM

[[ "$mode" == host ]] && ip -n pause addr replace "$NETWORK" dev core
log "$mode: a change every ${interval} s; stop with Ctrl-C or SIGTERM"
while :; do
	case "$mode" in
	route)
		ip -n pause route replace "$ROUTE" via "$GATEWAY" dev core
		n=$((n + 1)) && sleep "$interval"
		ip -n pause route del "$ROUTE"
		;;
	host)
		h=$((n / 2 % 250 + 2))
		ip -n pause neigh replace "10.100.0.$h" lladdr "02:00:00:00:01:$(printf %02x "$h")" \
			dev core nud permanent
		n=$((n + 1)) && sleep "$interval"
		ip -n pause neigh del "10.100.0.$h" dev core
		;;
	esac
	n=$((n + 1)) && sleep "$interval"
done
