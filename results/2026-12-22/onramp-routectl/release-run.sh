#!/bin/bash
# release-run.sh: upgrade the running core to the reworked chart in /tmp/newcharts
# with its default images and settings, then check the UPF pod.
K="kubectl -n aether-5gc"; C=/tmp/newcharts/sdcore-helm-charts
helm -n aether-5gc get values sd-core -o json | jq 'del(."omec-user-plane".images, ."omec-user-plane".config.gratuitousArp, ."omec-user-plane".config.upf.routeControl)' > /tmp/release-values.json
helm dep up $C > /tmp/dep.log 2>&1 || tail -3 /tmp/dep.log
$K get pods --no-headers -o custom-columns=N:.metadata.name,U:.metadata.uid | sort > /tmp/pods-before
helm -n aether-5gc upgrade sd-core $C --reset-values -f /tmp/release-values.json 2>&1 | grep -E 'STATUS|Error'
timeout 100 $K rollout status statefulset/upf | tail -1; sleep 4
$K get pods --no-headers -o custom-columns=N:.metadata.name,U:.metadata.uid | sort | diff /tmp/pods-before - | grep '^>'
$K get pod upf-0 -o json | jq -r '.status.containerStatuses[] | "\(.name) \(.image) ready=\(.ready) restarts=\(.restartCount)"'
$K logs upf-0 -c routectl | cut -c1-250 | tail -5
$K get svc upf-http --no-headers
