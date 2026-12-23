#!/bin/bash
# ue-run.sh LABEL: one gNBsim run, with BESS's next-hop counters and route tables around it.
L=$1; D=~/results/$L; mkdir -p $D; K="kubectl -n aether-5gc"
ctrs() { for m in $($K exec upf-0 -c bessd -- ./bessctl show module 2>/dev/null | grep -oE '(access|core)(DstMAC[0-9A-F]{12}|bad_route)' | sort -u); do
  echo "$m $($K exec upf-0 -c bessd -- ./bessctl show module $m 2>/dev/null | grep -E -- '-> 0:' | grep -oE 'packets +[0-9]+' | awk '{print $2}')"; done; }
for m in accessRoutes coreRoutes; do echo "== $m"; $K exec upf-0 -c bessd -- ./bessctl command module $m dump EmptyArg 2>/dev/null; done > $D/routes.txt
ctrs > $D/before.txt
cd ~/aether-onramp; T0=$(date +%s); timeout 150 make aether-gnbsim-run > $D/gnbsim-run.log 2>&1; echo "run exit=$? in $(( $(date +%s) - T0 )) s"
ctrs > $D/after.txt
sudo docker exec gnbsim-1 cat summary.log | tee $D/summary.log | tail -12
echo "module before after"; join $D/before.txt $D/after.txt
