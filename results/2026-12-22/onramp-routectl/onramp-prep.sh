#!/bin/bash
# onramp-prep.sh UPF_SHA: prepare a single CloudLab node for OnRamp with the
# chart's Go route controller. Test traffic stays on a dummy interface.
set -euo pipefail
SHA=$1
cd ~
echo "== inbound filter on eno1: SSH, ICMP, DHCP and replies only"
sudo iptables -t mangle -N ONLY-SSH 2>/dev/null || sudo iptables -t mangle -F ONLY-SSH
sudo iptables -t mangle -A ONLY-SSH -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
sudo iptables -t mangle -A ONLY-SSH -p icmp -j RETURN
sudo iptables -t mangle -A ONLY-SSH -p tcp --dport 22 -j RETURN
sudo iptables -t mangle -A ONLY-SSH -p udp --dport 68 -j RETURN
sudo iptables -t mangle -A ONLY-SSH -j DROP
sudo iptables -t mangle -C PREROUTING -i eno1 -j ONLY-SSH 2>/dev/null || sudo iptables -t mangle -A PREROUTING -i eno1 -j ONLY-SSH
echo "== dummy data interface"
printf '[NetDev]\nName=data0\nKind=dummy\n' | sudo tee /etc/systemd/network/05-data0.netdev > /dev/null
printf '[Match]\nName=data0\n\n[Network]\nLinkLocalAddressing=no\nAddress=10.77.0.1/24\n' | sudo tee /etc/systemd/network/10-data0.network > /dev/null
sudo networkctl reload; sleep 3; ip -br addr show data0
echo "== packages"
sudo DEBIAN_FRONTEND=noninteractive apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ansible docker.io docker-buildx jq > /tmp/apt.log 2>&1
ansible --version | head -1; docker --version
echo "== sources"
[ -d aether-onramp ] || git clone -q --recurse-submodules https://github.com/opennetworkinglab/aether-onramp.git
[ -d charts/sdcore-helm-charts ] || { mkdir -p charts; git clone -q -b routectl-go https://github.com/andybavier/sdcore-helm-charts.git charts/sdcore-helm-charts; }
[ -d upf ] || git clone -q https://github.com/omec-project/upf.git
git -C upf checkout -q "$SHA"
for d in aether-onramp charts/sdcore-helm-charts upf; do echo "$d: $(git -C $d log -1 --format='%h %s')"; done
(cd aether-onramp && ansible-galaxy collection install -r requirements.yml > /tmp/galaxy.log 2>&1 && echo "collections ok")
echo "== pfcp image"
T0=$(date +%s)
sudo docker build --target pfcp -t "localhost/upf-pfcp:${SHA:0:8}" upf > /tmp/pfcp-build.log 2>&1
echo "built in $(( $(date +%s) - T0 )) s"
sudo docker run --rm --entrypoint /bin/routectl "localhost/upf-pfcp:${SHA:0:8}" -h 2>&1 | head -8
df -h / | tail -1
