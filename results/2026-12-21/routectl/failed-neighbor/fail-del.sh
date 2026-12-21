#!/bin/bash
# fail-del.sh: delete access's gateway neighbor entry outright, watch, restore.
GW=198.18.0.2
neigh() { ip -n pause neigh show $GW dev access | awk '{print $NF}'; }
routes() { docker exec bess ./bessctl command module accessRoutes dump EmptyArg 2>/dev/null | tr -s ' \n' ' ' | sed 's/response: //; s/routes //g'; }
t() { date +%s.%N; }
mac=$(ip -n pause neigh show $GW dev access | awk '{for (i = 1; i < NF; i++) if ($i == "lladdr") print $(i + 1)}')
[[ -n "$mac" ]] || { echo "no MAC for $GW"; exit 1; }
T0=$(t)
ip -n pause neigh del $GW dev access
echo "deleted the entry at 0 s"
last=""
for i in $(seq 1 60); do
	now=$(echo "$(t) - $T0" | bc)
	line="$(neigh) | $(routes)"
	[[ "$line" != "$last" ]] && { printf '%6.1f s  %s\n' "$now" "${line:-none}"; last=$line; }
	sleep 0.3
done
curl -s localhost:8081/metrics | grep -E '^routectl_(unresolved_routes|probe_errors_total)'
T1=$(t)
ip -n pause neigh replace $GW lladdr "$mac" dev access nud permanent
until [[ "$(routes)" == *'prefix: "11.1.1.128" prefix_len: 25 }'* ]]; do sleep 0.2; done
echo "restored; gNB route back on its MAC after $(echo "$(t) - $T1" | bc) s: $(routes)"
docker logs --since 60s bess-routectl 2>&1 | grep reconciled | cut -c1-200
