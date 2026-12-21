#!/bin/bash
D=/tmp/routectl-results/n512
show() {
	curl -s localhost:8081/status > $D/$1-status.json
	python3 - $D/$1-status.json "$1" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
print(sys.argv[2], "time", s["time"], s["durations"], "desired", len(s["desired"]), "applied", len(s["applied"]), "set", len(s.get("set", [])), "removed", len(s.get("removed", [])))
PY
}
sleep 35
show steady
T0=$(date +%s.%N); docker restart bess-routectl > /dev/null; T1=$(date +%s.%N)
echo "restart took $(echo "$T1 - $T0" | bc) s"
sleep 3
show adopted
bash /tmp/n512.sh count
curl -s localhost:8081/metrics | grep -E '^routectl_(reconciles_total|reconciles_changed_total)'
