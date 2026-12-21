#!/bin/bash
D=/tmp/routectl-results/n512
bash /tmp/n512.sh add
T0=$(cat $D/t-add)
n=0
until [[ "$(bash /tmp/n512.sh count)" == "core routes 514, coreDstMAC modules 513" ]]; do
	sleep 0.2; ((++n < 300)) || { echo "not complete after 60+ s: $(bash /tmp/n512.sh count)"; break; }
done
T1=$(date +%s.%N)
echo "$(bash /tmp/n512.sh count) after $(echo "$T1 - $T0" | bc) s (polling)"
docker logs --since 120s bess-routectl 2>&1 | grep -E 'reconcil' | sed -E 's/set \[[^]]*\]/set [...]/' | cut -c1-200
echo "reconciles since add: $(docker logs --since 120s bess-routectl 2>&1 | grep -c reconciled)"
curl -s localhost:8081/status > $D/add-status.json
python3 - $D/add-status.json <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
print("status time", s["time"], "durations", s["durations"])
print("desired", len(s["desired"]), "applied", len(s["applied"]), "set", len(s.get("set", [])), "removed", len(s.get("removed", [])))
for k in ("unresolved", "errors", "failed"):
    if s.get(k): print(k, s[k][:5])
PY
curl -s localhost:8081/metrics | grep -E '^routectl_(reconciles_total|reconciles_changed_total|route_failures_total|unresolved_routes)'
