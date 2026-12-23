#!/bin/bash
# prom-check.sh LABEL: Prometheus's UPF targets and routectl's series.
NS=$(kubectl get prometheus -A -o jsonpath='{.items[0].metadata.namespace}')
IP=$(kubectl -n $NS get svc -o json | jq -r '[.items[] | select(.metadata.name|test("prometheus$")) | .spec.clusterIP][0]')
q() { curl -s -m 5 "http://$IP:9090/api/v1/$1"; }
echo "[$1] targets:"; q 'targets?state=active' | jq -r '.data.activeTargets[] | select(.labels.namespace=="aether-5gc") | "\(.scrapeUrl) job=\(.labels.job) endpoint=\(.labels.endpoint) \(.health) \(.lastError)"'
echo "[$1] routectl_reconciles_total:"; q 'query?query=routectl_reconciles_total' | jq -r '.data.result[] | "\(.metric.pod) \(.metric.container) result=\(.metric.result) \(.value[1])"'
