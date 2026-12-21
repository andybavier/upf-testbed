#!/bin/bash
# n512.sh add|del|count|status: 512 static neighbors on 10.100.0.0/22 on core,
# each with its own MAC, in the pause namespace.
set -u
D=/tmp/routectl-results/n512; mkdir -p $D
count() {
	docker exec bess ./bessctl command module coreRoutes dump EmptyArg 2>/dev/null | grep -c 'prefix:'
}
mods() { docker exec bess ./bessctl show module 2>/dev/null | grep -cE '^ +coreDstMAC'; }
case $1 in
add)
	{
		echo "address add 10.100.0.1/22 dev core"
		for i in $(seq 2 513); do
			printf 'neigh replace 10.100.%d.%d lladdr 02:00:00:00:%02x:%02x dev core nud permanent\n' $((i / 256)) $((i % 256)) $((i / 256)) $((i % 256))
		done
	} > $D/add.batch
	date +%s.%N > $D/t-add
	ip -n pause -batch $D/add.batch
	;;
del)
	date +%s.%N > $D/t-del
	ip -n pause addr del 10.100.0.1/22 dev core
	ip -n pause neigh flush dev core to 10.100.0.0/22
	;;
count) echo "core routes $(count), coreDstMAC modules $(mods)" ;;
esac
