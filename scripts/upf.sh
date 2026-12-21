#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# upf.sh build [--repo URL] [--ref REF] | start [OPTIONS] | stop | status
#
# Build the BESS UPF from a UPF branch and run it in DPDK mode on the upf
# node's experiment ports, the way the UPF's scripts/docker_setup.sh does, with
# the addresses the PTF tests expect. `start` takes upf-config.py's options:
# --usage-reporting, --urr-poll-interval D, --heartbeats, --gtpu-path-monitoring
# and --table-size NAME=N; and --route-control python|go, which picks the route
# controller: route_control.py from the bess image (the default), or
# /bin/routectl from the pfcp image, serving /status and /metrics on port 8081.

set -euo pipefail
source "$(dirname "$0")/lib.sh"
require_root

UPF_REPO=https://github.com/omec-project/upf
UPF_REF=main
CONF="$STATE_DIR/upf-conf"
LOGDIR=/var/log/upf-testbed
BESSD_PORT=10514
GUI_PORT=8000
METRICS_PORT=8080
PFCP_PORT=8805
ROUTECTL_PORT=8081
CONTAINERS=(bess-routectl bess-pfcp bess-web bess pause)

# From scripts/docker_setup.sh; the PTF tests assume them (N3_IP, GNB_IP and a
# route to PDN_IP in ptf/tests/linerate/common.py). Index 0 is access (N3),
# 1 is core (N6), matching the ports in ports.env.
IFACES=(access core)
IPADDRS=(198.18.0.1/30 198.19.0.1/30)
NHIPADDRS=(198.18.0.2 198.19.0.2)
ROUTES=("11.1.1.128/25" "0.0.0.0/0")

image_tag() {
	cat "$SRC/VERSION"
}

build() {
	while (($#)); do
		case "$1" in
		--repo) UPF_REPO="$2" && shift ;;
		--ref) UPF_REF="$2" && shift ;;
		*) die "unknown option $1" ;;
		esac
		shift
	done
	if [[ ! -d "$SRC/.git" ]]; then
		git clone -q "$UPF_REPO" "$SRC"
	fi
	git -C "$SRC" fetch -q "$UPF_REPO" "$UPF_REF"
	git -C "$SRC" checkout -q --detach FETCH_HEAD
	log "Building upf-bess and upf-pfcp from $UPF_REPO $UPF_REF ($(git -C "$SRC" rev-parse --short HEAD)); log in $LOGDIR/upf-build.log"
	make -C "$SRC" docker-build > "$LOGDIR/upf-build.log" 2>&1 ||
		die "build failed; see $LOGDIR/upf-build.log"
	# The images carry no commit label, so remember which commit they're from.
	echo "$UPF_REPO $UPF_REF $(git -C "$SRC" rev-parse HEAD)" > "$STATE_DIR/upf-image-commit"
	log "Built upf-bess:$(image_tag) and upf-pfcp:$(image_tag)"
}

stop() {
	docker rm -f "${CONTAINERS[@]}" > /dev/null 2>&1 || true
	rm -f /var/run/netns/pause
	# Remove this script's firewall rules. A delete has to repeat a rule's
	# whole match, so take each as iptables -S prints it.
	local rule args
	while read -r rule; do
		read -ra args <<< "${rule/#-A /-D }"
		iptables "${args[@]}"
	done < <(iptables -S DOCKER-USER 2> /dev/null | grep -- "--comment upf-testbed")
}

# Docker publishes BESS's gRPC, web and metrics ports, pfcpiface's PFCP port
# and routectl's HTTP port on the public control network; only let the trex
# node reach them.
firewall() {
	local trex_ip control
	trex_ip="$(python3 "$TESTBED_DIR/scripts/manifest.py" ip trex)"
	control="$(control_iface)"
	iptables -I DOCKER-USER -i "$control" ! -s "$trex_ip" -p tcp \
		-m multiport --dports "$BESSD_PORT,$GUI_PORT,$METRICS_PORT,$ROUTECTL_PORT" \
		-m comment --comment upf-testbed -j DROP
	iptables -I DOCKER-USER -i "$control" ! -s "$trex_ip" -p udp --dport "$PFCP_PORT" \
		-m comment --comment upf-testbed -j DROP
}

start() {
	local config_opts=() route_control=python
	while (($#)); do
		case "$1" in
		--usage-reporting | --heartbeats | --gtpu-path-monitoring) config_opts+=("$1") ;;
		--urr-poll-interval | --table-size) config_opts+=("$1" "$2") && shift ;;
		--route-control) route_control="$2" && shift ;;
		*) die "unknown option $1" ;;
		esac
		shift
	done
	load_ports
	[[ -n "${PORT0_PEER_MAC:-}" ]] || die "ports.env has no peer MACs; rerun startup.sh"
	local tag
	tag="$(image_tag)"
	docker image inspect "upf-bess:$tag" > /dev/null 2>&1 || die "no upf-bess:$tag image; run upf.sh build first"
	case "$route_control" in
	python) ;;
	go)
		# Images built before omec-project/upf#1493 have no routectl;
		# docker exits 127 when the entrypoint is missing.
		local rc=0
		docker run --rm --entrypoint /bin/routectl "upf-pfcp:$tag" -h > /dev/null 2>&1 || rc=$?
		((rc != 126 && rc != 127)) || die "upf-pfcp:$tag has no /bin/routectl; build a UPF that includes omec-project/upf#1493"
		;;
	*) die "--route-control must be python or go, not $route_control" ;;
	esac

	"$TESTBED_DIR/scripts/wire.sh" stop
	stop

	rm -rf "$CONF"
	cp -r "$SRC/conf" "$CONF"
	python3 "$TESTBED_DIR/scripts/upf-config.py" "${config_opts[@]}" "$SRC/conf/upf.jsonc" "$CONF/upf.jsonc"
	echo "${config_opts[*]}" > "$STATE_DIR/upf-config-opts"
	echo "$route_control" > "$STATE_DIR/upf-route-control"

	docker run --name pause -td --restart unless-stopped \
		-p "$BESSD_PORT:$BESSD_PORT" -p "$GUI_PORT:$GUI_PORT" -p "$METRICS_PORT:$METRICS_PORT" \
		-p "$PFCP_PORT:$PFCP_PORT/udp" -p "$ROUTECTL_PORT:$ROUTECTL_PORT" \
		--hostname "$(hostname)" registry.k8s.io/pause > /dev/null
	firewall
	mkdir -p /var/run/netns
	ln -sf "$(docker inspect --format='{{.NetworkSettings.SandboxKey}}' pause)" /var/run/netns/pause

	# Each DPDK port gets a veth in the pause namespace with its name, MAC and
	# PCI address (as the alias, which the BESS pipeline looks up), for ARP and
	# ICMP through the kernel. Neighbors are static: the TRex ports.
	local i pci mac peer
	for i in 0 1; do
		pci="PORT${i}_PCI" mac="PORT${i}_MAC" peer="PORT${i}_PEER_MAC"
		ip netns exec pause ip link add "${IFACES[$i]}" type veth peer name "${IFACES[$i]}-vdev"
		ip netns exec pause ip link set "${IFACES[$i]}" address "${!mac}" alias "${!pci}" up
		ip netns exec pause ip link set "${IFACES[$i]}-vdev" up
		ip netns exec pause ip addr add "${IPADDRS[$i]}" dev "${IFACES[$i]}"
		ip netns exec pause ip neigh replace "${NHIPADDRS[$i]}" lladdr "${!peer}" dev "${IFACES[$i]}"
		ip netns exec pause ip route add "${ROUTES[$i]}" via "${NHIPADDRS[$i]}" metric 100
	done

	local devices=(--device=/dev/vfio/vfio) group cpus
	for pci in $(port_pcis); do
		group="$(basename "$(readlink -f "/sys/bus/pci/devices/$pci/iommu_group")")"
		devices+=("--device=/dev/vfio/$group")
	done
	cpus="$(node_cpus "$PORT0_NUMA" | sed -n 2,3p | paste -sd, -)"

	docker run --name bess -td --restart unless-stopped \
		--cpuset-cpus="$cpus" \
		--ulimit memlock=-1 -v /dev/hugepages:/dev/hugepages \
		-v "$CONF:/opt/bess/bessctl/conf" \
		--net container:pause --cap-add IPC_LOCK "${devices[@]}" \
		"upf-bess:$tag" -grpc-url="0.0.0.0:$BESSD_PORT" > /dev/null
	sleep 10
	if ! docker exec bess ./bessctl run up4 > "$LOGDIR/up4.log" 2>&1; then
		tail -n 30 "$LOGDIR/up4.log"
		docker logs bess 2>&1 | tail -n 30
		die "the up4 pipeline did not start; see $LOGDIR/up4.log"
	fi

	docker run --name bess-web -d --restart unless-stopped \
		--net container:bess --entrypoint bessctl \
		"upf-bess:$tag" http 0.0.0.0 "$GUI_PORT" > /dev/null
	docker run --name bess-pfcp -td --restart on-failure \
		--net container:pause -v "$CONF/upf.jsonc:/conf/upf.jsonc" \
		"upf-pfcp:$tag" -config /conf/upf.jsonc > /dev/null
	if [[ "$route_control" == go ]]; then
		# routectl reads the interface names (access and core, set by
		# upf-config.py) and the log level from upf.jsonc.
		docker run --name bess-routectl -td --restart unless-stopped \
			--net container:pause -v "$CONF/upf.jsonc:/conf/upf.jsonc" \
			--entrypoint /bin/routectl \
			"upf-pfcp:$tag" -config /conf/upf.jsonc \
			-bess "localhost:$BESSD_PORT" -http ":$ROUTECTL_PORT" > /dev/null
	else
		docker run --name bess-routectl -td --restart unless-stopped \
			-v "$CONF/route_control.py:/route_control.py" \
			--net container:pause --pid container:bess \
			--entrypoint /route_control.py \
			"upf-bess:$tag" -i "${IFACES[@]}" > /dev/null
	fi
	log "UPF is up on CPUs $cpus: access ${PORT0_PCI}, core ${PORT1_PCI}; BESS gRPC on port $BESSD_PORT"
	log "Images built from: $(cat "$STATE_DIR/upf-image-commit" 2> /dev/null || echo unknown)"
	log "Config options: ${config_opts[*]:-none}; PFCP on UDP port $PFCP_PORT"
	log "Route control: $route_control$([[ "$route_control" == go ]] && echo "; /status and /metrics on port $ROUTECTL_PORT")"
}

status() {
	echo "images built from: $(cat "$STATE_DIR/upf-image-commit" 2> /dev/null || echo unknown)"
	echo "config options: $(cat "$STATE_DIR/upf-config-opts" 2> /dev/null || echo none)"
	echo "route control: $(cat "$STATE_DIR/upf-route-control" 2> /dev/null || echo python)"
	docker ps --filter name=bess --filter name=pause --format '{{.Names}}\t{{.Status}}'
	docker exec bess ./bessctl show port 2> /dev/null || true
	if [[ "$(cat "$STATE_DIR/upf-route-control" 2> /dev/null)" == go ]]; then
		curl -s -m 2 "http://localhost:$ROUTECTL_PORT/status" || echo "routectl /status did not answer"
		echo
	fi
}

case "${1:-}" in
build)
	shift
	build "$@"
	;;
start)
	shift
	start "$@"
	;;
stop)
	stop
	log "UPF stopped"
	;;
status) status ;;
*) die "usage: upf.sh build [--repo URL] [--ref REF] | start [--usage-reporting] [--urr-poll-interval D] [--heartbeats] [--gtpu-path-monitoring] [--table-size NAME=N] [--route-control python|go] | stop | status" ;;
esac
