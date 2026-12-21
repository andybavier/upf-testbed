#!/bin/bash
D=/tmp/routectl-results/n512
t() { date +%s.%N; }
T0=$(t); docker restart bess > /dev/null; sleep 10
docker exec bess ./bessctl run up4 > $D/up4.log 2>&1; T1=$(t)
echo "up4 finished $(echo "$T1 - $T0" | bc) s after the restart began"
n=0
until [[ "$(bash /tmp/n512.sh count)" == "core routes 514, coreDstMAC modules 513" ]]; do
	sleep 0.2; ((++n < 300)) || { echo "not complete: $(bash /tmp/n512.sh count)"; break; }
done
T2=$(t)
echo "$(bash /tmp/n512.sh count) $(echo "$T2 - $T1" | bc) s after up4 finished (polling)"
curl -s localhost:8081/status > $D/bessd-status.json
python3 -c "import json; s=json.load(open('$D/bessd-status.json')); print(s['time'], s['durations'], 'set', len(s.get('set',[])))"
docker logs --since 90s bess-routectl 2>&1 | grep -E 'reconnected|reconciled|failed' | sed -E 's/set \[[^]]*\]/set [...]/' | cut -c1-170 | tail -12
