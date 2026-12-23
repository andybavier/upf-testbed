#!/bin/bash
# neigh-recover.sh: delete each gateway's neighbor entry in the UPF pod and
# watch routectl bring it back with a probe (nothing else pings the gateways).
K="kubectl -n aether-5gc"
since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
CID=$($K get pod upf-0 -o json | jq -r '.status.containerStatuses[]|select(.name=="bessd").containerID' | sed 's|.*//||')
PID=$(sudo /var/lib/rancher/rke2/bin/crictl --runtime-endpoint unix:///run/k3s/containerd/containerd.sock inspect "$CID" | jq .info.pid)
N="sudo nsenter -t $PID -n"
timeout 8 $N ip -ts monitor neigh dev access > /tmp/neigh-mon.txt 2>&1 &
sleep 1
$N ip neigh del 192.168.252.1 dev access; echo "deleted access gateway entry at $(date -u +%T.%3N)"
sleep 4; $N ip neigh show dev access
$N ip neigh del 192.168.250.1 dev core; echo "deleted core gateway entry at $(date -u +%T.%3N)"
sleep 4; $N ip neigh show dev core
wait; cat /tmp/neigh-mon.txt
$K logs upf-0 -c routectl --since-time="$since" | cut -c1-260
