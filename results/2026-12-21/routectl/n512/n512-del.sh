#!/bin/bash
# n512-del.sh LABEL: remove the /22 and its neighbors, time until routes are gone, then wait 35 s for modules.
D=/tmp/routectl-results/n512
bash /tmp/n512.sh del
T0=$(cat $D/t-del)
n=0
until [[ "$(bash /tmp/n512.sh count)" == core\ routes\ 2,* ]]; do
	sleep 0.5; ((++n < 120)) || { echo "$1: routes not gone after $(echo "$(date +%s.%N) - $T0" | bc) s: $(bash /tmp/n512.sh count)"; gone=no; break; }
done
T1=$(date +%s.%N)
[[ ${gone:-yes} == yes ]] && echo "$1: routes down to 2 after $(echo "$T1 - $T0" | bc) s: $(bash /tmp/n512.sh count)"
sleep 35
echo "$1: 35 s later: $(bash /tmp/n512.sh count)"
