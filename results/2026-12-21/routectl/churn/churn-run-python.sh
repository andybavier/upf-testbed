#!/bin/zsh
# churn-run.sh LABEL MODE: fresh Go UPF, churn MODE (none|route|host) on the upf node, PTF baseline from trex.
label=$1 mode=$2
SHA=$(cat /private/tmp/claude-501/s/823896629678/scratchpad/routectl-sha)
S=/private/tmp/claude-501/s/823896629678
ssh -o BatchMode=yes -o ServerAliveInterval=30 acb@c220g5-111301.wisc.cloudlab.us 'sudo /local/repository/scripts/upf.sh start' < /dev/null 2>&1 | tail -1
sleep 15
if [[ $mode != none ]]; then
	ssh -o BatchMode=yes acb@c220g5-111301.wisc.cloudlab.us "sudo bash -c 'nohup bash /tmp/churn.sh $mode > /tmp/churn-$label.log 2>&1 & echo \$! > /tmp/churn.pid'" < /dev/null
fi
ssh -o BatchMode=yes -o ServerAliveInterval=30 acb@c220g5-111302.wisc.cloudlab.us "sudo /local/repository/scripts/ptf.sh --upf-ref $SHA --label routectl-churn-python-$label linerate baseline" < /dev/null > $S/churn-python-$label.out 2>&1
echo "$label ptf exit=$?"; grep -E '^(Ran|OK|FAILED)|Results are in' $S/churn-python-$label.out
ssh -o BatchMode=yes acb@c220g5-111301.wisc.cloudlab.us "if [ -f /tmp/churn.pid ]; then sudo kill \$(cat /tmp/churn.pid); sleep 1; sudo rm -f /tmp/churn.pid; cat /tmp/churn-$label.log; fi; curl -s localhost:8081/metrics | grep -E '^routectl_(reconciles_total|reconciles_changed_total|route_failures_total)'; curl -s localhost:8081/metrics | grep -E 'step_duration_seconds_(sum|count)\{step=\"apply\"'" < /dev/null
