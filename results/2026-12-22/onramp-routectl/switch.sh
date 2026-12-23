#!/bin/bash
# switch.sh python|go: change the chart's route controller with helm upgrade; report what restarted and when routes resolved.
I=$1; K="kubectl -n aether-5gc"; D=~/results/switch-$I; mkdir -p $D
R=$(helm -n aether-5gc list -o json | jq -r '.[] | select(.chart|startswith("sd-core")) | .name')
$K get pods --no-headers -o custom-columns=N:.metadata.name,U:.metadata.uid | sort > $D/pods-before.txt
echo "release $R -> $I at $(date -u +%T)"; T0=$(date +%s)
helm -n aether-5gc upgrade "$R" /tmp/sdcore-helm-charts/sdcore-helm-charts --reuse-values --set omec-user-plane.config.upf.routeControl.implementation=$I > $D/helm.log 2>&1 || { tail -5 $D/helm.log; exit 1; }
timeout 100 $K rollout status statefulset/upf 2>&1 | tail -1; echo "UPF ready after $(( $(date +%s) - T0 )) s"
sleep 5
$K get pods --no-headers -o custom-columns=N:.metadata.name,U:.metadata.uid | sort > $D/pods-after.txt
echo "replaced:"; diff $D/pods-before.txt $D/pods-after.txt
$K get pod upf-0 -o json | jq -r '.spec.containers[] | select(.name=="routectl") | "\(.image) \(.command) \(.args)"'
$K get svc upf-http --no-headers
for m in accessRoutes coreRoutes; do $K exec upf-0 -c bessd -- ./bessctl command module $m dump EmptyArg 2>/dev/null | tr -s ' \n' ' '; echo; done
$K logs upf-0 -c routectl | cut -c1-230 | tail -12
