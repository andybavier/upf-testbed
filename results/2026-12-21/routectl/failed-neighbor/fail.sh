#!/bin/bash
# fail.sh: make access's gateway 198.18.0.2 a dynamic (STALE) neighbor, let
# routectl's probes and the kernel take it to FAILED (no ARP reply comes back:
# no kernel slow path), watch the routes move to the drop gate, then restore.
D=/tmp/routectl-results/fail; mkdir -p $D
GW=198.18.0.2
neigh() { ip -n pause neigh show $GW dev access | awk '{print $NF}'; }
routes() { docker exec bess ./bessctl command module accessRoutes dump EmptyArg 2>/dev/null | tr -s ' \n' ' ' | sed 's/response: //; s/routes //g'; }
st() { curl -s localhost:8081/status | python3 -c 'import json,sys; s=json.load(sys.stdin); print("unresolved", s.get("unresolved", []), "probe", s.get("probe", s.get("probed", "")))' 2>/dev/null; }
t() { date +%s.%N; }
mac=$(ip -n pause neigh show $GW dev access | awk '{for (i = 1; i < NF; i++) if ($i == "lladdr") print $(i + 1)}')
[[ -n "$mac" ]] || { echo "no MAC for $GW"; exit 1; }
echo "gateway MAC $mac, state $(neigh)"
echo "before: $(routes)"
T0=$(t)
ip -n pause neigh replace $GW lladdr "$mac" dev access nud stale
echo "set STALE at 0 s"
last=""
while :; do
	now=$(echo "$(t) - $T0" | bc); s=$(neigh); r=$(routes)
	line="$s | $r"
	[[ "$line" != "$last" ]] && { printf '%6.1f s  %s\n' "$now" "$line"; last=$line; }
	[[ "$r" == *'prefix: "11.1.1.128" prefix_len: 25 gate: 8191'* ]] && break
	(( $(echo "$now > 90" | bc) )) && { echo "no drop after 90 s"; break; }
	sleep 0.3
done
echo "status: $(st)"
curl -s localhost:8081/metrics | grep -E '^routectl_(unresolved_routes|probe_errors_total|reconciles_changed_total)'
sleep 10
echo "10 s later: $(neigh) | $(routes)"
T1=$(t)
ip -n pause neigh replace $GW lladdr "$mac" dev access nud permanent
until [[ "$(routes)" == *'prefix: "11.1.1.128" prefix_len: 25 }'* ]]; do sleep 0.2; done
echo "restored PERMANENT; gNB route back on its MAC after $(echo "$(t) - $T1" | bc) s: $(routes)"
echo "status: $(st)"
docker logs --since 150s bess-routectl 2>&1 | grep -E 'reconciled|failed|unresolved|probe' | cut -c1-230
