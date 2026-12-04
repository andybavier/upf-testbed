# SPDX-License-Identifier: Apache-2.0
# shellcheck shell=bash disable=SC2034
# Shared settings and helpers for the testbed scripts. Source, don't run.

TESTBED_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE_DIR=/var/lib/upf-testbed
PORTS_ENV="$STATE_DIR/ports.env"
TREX_DIR="${TREX_DIR:-/opt/trex}"
TREX_VERSION="${TREX_VERSION:-v3.08}"
# The UPF checkout the trex node tests from (ptf.sh, harness.sh).
SRC="$STATE_DIR/src/upf"

# Experiment port addresses from profile.py, in TRex port order: port 0 is
# access (N3), port 1 is core (N6), matching the UPF's PTF tests.
PORT_SUBNETS=(10.10.1 10.10.2)

log() {
	echo "[$(date -u +%H:%M:%S)] $*" >&2
}

die() {
	log "ERROR: $*"
	exit 1
}

# Print the interface that holds an address in the given /24, if any.
iface_in_subnet() {
	ip -o -4 addr show | awk -v prefix="$1." 'index($4, prefix) == 1 { print $2; exit }'
}

# Load PORT<n>_{IFACE,PCI,MAC,NUMA,DRIVER,FIRMWARE} written by record_ports.
load_ports() {
	[[ -f "$PORTS_ENV" ]] || die "$PORTS_ENV is missing; has startup.sh run?"
	# shellcheck source=/dev/null
	source "$PORTS_ENV"
}

port_pcis() {
	load_ports
	echo "$PORT0_PCI $PORT1_PCI"
}

# Ubuntu's dpdk package has installed dpdk-devbind under both names.
devbind() {
	if command -v dpdk-devbind.py > /dev/null; then
		dpdk-devbind.py "$@"
	else
		dpdk-devbind "$@"
	fi
}

# Print one CPU per physical core on a NUMA node, skipping CPU 0's core.
node_cpus() {
	local node="$1"
	((node < 0)) && node=0
	lscpu -p=CPU,CORE,NODE |
		awk -F, -v node="$node" '!/^#/ && $3 == node && !seen[$2]++ && $1 != 0 { print $1 }'
}

require_root() {
	((EUID == 0)) || die "run this with sudo"
}

# The control network interface.
control_iface() {
	ip -o route get 1.1.1.1 | awk '{ for (i = 1; i < NF; i++) if ($i == "dev") print $(i + 1) }'
}

# Check out a UPF branch in $SRC, discarding local edits a previous run made.
# checkout_upf REPO REF FETCH: with FETCH 0, test the checkout as it is.
checkout_upf() {
	local repo="$1" ref="$2" fetch="$3"
	if ((fetch)); then
		[[ -d "$SRC/.git" ]] || git clone -q "$repo" "$SRC"
		git -C "$SRC" fetch -q "$repo" "$ref"
		git -C "$SRC" reset -q --hard
		git -C "$SRC" checkout -q --detach FETCH_HEAD
	fi
	git -C "$SRC" reset -q --hard
}

# Build the PTF image and BESS Python protobufs if $SRC's commit doesn't have
# them. The harness runs in the same image.
ensure_ptf_image() {
	local commit
	commit="$(git -C "$SRC" rev-parse HEAD)"
	if [[ "$(cat "$STATE_DIR/ptf-image-commit" 2> /dev/null)" != "$commit" ]] ||
		! docker image inspect bess-upf-ptf > /dev/null 2>&1; then
		log "Building the PTF image; log in /var/log/upf-testbed/ptf-build.log"
		make -C "$SRC/ptf" build > /var/log/upf-testbed/ptf-build.log 2>&1 ||
			die "PTF build failed; see /var/log/upf-testbed/ptf-build.log"
		echo "$commit" > "$STATE_DIR/ptf-image-commit"
	fi
}

# Keep TRex's control ports off the public control network.
close_trex_ports() {
	local control port
	control="$(control_iface)"
	for port in 4500 4501 8090; do
		iptables -C INPUT -i "$control" -p tcp --dport "$port" -j DROP 2> /dev/null ||
			iptables -I INPUT -i "$control" -p tcp --dport "$port" -j DROP
	done
}
