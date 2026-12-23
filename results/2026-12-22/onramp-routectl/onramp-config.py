# onramp-config.py: point OnRamp at data0, the local charts and the Go controller.
import os, secrets, yaml
from pathlib import Path
home = Path.home(); r = home / "aether-onramp"; ip = "128.110.217.156"
hosts = f"""[all]
node1 ansible_host={ip} ansible_connection=local ansible_user={os.environ['USER']} ansible_python_interpreter=/usr/bin/python3

[master_nodes]
node1

[worker_nodes]

[gnbsim_nodes]
node1
"""
(r / "hosts.ini").write_text(hosts)
p = r / "vars/main.yml"; v = yaml.safe_load(p.read_text())
v["k8s"]["rke2"]["config"]["token"] = secrets.token_hex(16)
c = v["core"]
c["networks"]["access"]["iface"] = "data0"
c["networks"]["core"] = {"iface": "data0"}
c["helm"].update(local_charts=True, chart_ref=str(home / "charts/sdcore-helm-charts/sdcore-helm-charts"))
c["amf"]["ip"] = ip
c["mongodb"] = {"members": 1, "arbiters": 0}
v["gnbsim"]["router"]["data_iface"] = "data0"
p.write_text(yaml.safe_dump(v, sort_keys=False)); p.chmod(0o600)
p = r / "deps/5gc/roles/core/templates/sdcore-5g-values.yaml"; s = p.read_text()
old = "omec-user-plane:\n  enable: true\n"
new = old + """  images:
    repository: ""
    tags:
      bess: ghcr.io/omec-project/upf-bess:rel-2.7.0
      pfcp: localhost/upf-pfcp:a3d1ea4f
      sriov: ghcr.io/omec-project/aether-cni:rel-1.4.2
      tools: ghcr.io/omec-project/pod-init:rel-1.3.2
"""
assert s.count(old) == 1; s = s.replace(old, new)
old = '  config:\n    upf:\n      name: "aether-upf"\n'
new = '  config:\n    gratuitousArp:\n      enabled: false\n    upf:\n      name: "aether-upf"\n      routeControl:\n        implementation: go\n'
assert s.count(old) == 1; p.write_text(s.replace(old, new))
print("configured")
