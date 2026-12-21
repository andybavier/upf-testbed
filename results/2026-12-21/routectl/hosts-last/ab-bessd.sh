#!/bin/bash
# ab-bessd.sh LABEL: fresh Go UPF, 512 hosts on core, then a bessd restart:
# time, from up4 finishing, the core default route and all 514 core routes.
L=$1
/local/repository/scripts/upf.sh start --route-control go 2>&1 | tail -1
sleep 15
bash /tmp/n512.sh add
until [[ "$(bash /tmp/n512.sh count)" == "core routes 514, coreDstMAC modules 513" ]]; do sleep 0.5; done
echo "$L: 512 hosts in place"
sleep 5
docker restart bess > /dev/null; sleep 10
docker cp /tmp/poll_routes.py bess:/tmp/poll_routes.py
docker exec bess ./bessctl run up4 > /tmp/up4-$L.log 2>&1; T1=$(date +%s.%N)
docker exec bess python3 /tmp/poll_routes.py 514 > /tmp/poll-$L.txt 2>&1
d=$(awk '/^default/ {print $2}' /tmp/poll-$L.txt); a=$(awk '/^all/ {print $2}' /tmp/poll-$L.txt)
echo "$L: default route on its next hop $(echo "$d - $T1" | bc) s after up4; all 514 core routes $(echo "$a - $T1" | bc) s after up4"
cat /tmp/poll-$L.txt
docker logs --since 60s bess-routectl 2>&1 | grep -E 'reconciled' | sed -E 's/(set|removed) \[[^]]*\]/\1 [...]/g' | cut -c1-120
curl -s localhost:8081/metrics | grep -E '^routectl_route_failures_total'
