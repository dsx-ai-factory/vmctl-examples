#!/bin/bash
# Configure only a dedicated nico-svpc-control-{a,b} guest.
set -euo pipefail
node=${1:?usage: configure-controller.sh a-or-b}
case "$node" in
  a) underlay=10.250.0.1; manager_mac=02:00:00:09:60:81;;
  b) underlay=10.250.0.3; manager_mac=02:00:00:09:60:82;;
  *) exit 2;;
esac
[[ $(cat /sys/class/net/ens18np0/address) == "$manager_mac" ]]
weave=nvcr.io/nvidia/doca/weave-system@sha256:1fbe5511ad0d722f37ecc3ef87f987da0921775329e7ed7e48e0d30ac5d383a5
mkdir -p /var/run/dpf/weave/grpc /var/run/dpf/weave/dhcp /var/lib/dpf/weave/db /var/lib/dpf/weave/flow-controller
ovs-vsctl --may-exist add-br br-underlay0 -- set Bridge br-underlay0 datapath_type=netdev
ovs-vsctl --may-exist add-port br-underlay0 ens18np0 -- set Interface ens18np0 type=system
ovs-vsctl --may-exist add-br br-host -- set Bridge br-host datapath_type=netdev
ovs-vsctl --may-exist add-port br-host ens18nc1pf0 -- set Interface ens18nc1pf0 type=system
ip link set br-underlay0 up
ip addr replace "$underlay/24" dev br-underlay0
mkdir -p /etc/systemd/network
printf '[Match]\nName=br-underlay0\n\n[Network]\nAddress=%s/24\nConfigureWithoutCarrier=yes\nLinkLocalAddressing=no\n\n[Link]\nRequiredForOnline=no\n' "$underlay" > /etc/systemd/network/20-svpc-underlay.network
networkctl reload
networkctl reconfigure br-underlay0
cat > /var/lib/dpf/weave/flow-controller/underlay-config.yaml <<'YAML'
nicIDType: mac
overlayNetworkPrefixLength: 12
interfaces:
  - pciAddress: "0000:01:00.0"
    underlayInterface: br-underlay0
    overlayDHCPInterface: nic0
    dhcpBridgeName: br-dhcp0
    dropBridgeName: br-drop0
YAML
# This first probe isolates Weave on plane 0. Xplane is a subsequent stage.
# Containers are intentionally created once; reruns must inspect existing state.
docker run -d --user 0 --name svpc-weave-dhcp --network host \
  --cap-add NET_ADMIN --cap-add NET_RAW --cap-add NET_BIND_SERVICE \
  -v /var/run/dpf/weave:/var/run/dpf/weave --entrypoint /weave-dhcp-agent "$weave" \
  --managed-interfaces nic0
docker run -d --user 0 --name svpc-weave-flow --network host \
  -e RECONCILE_INTERVAL=10s \
  -v /var/run/dpf/weave:/var/run/dpf/weave -v /var/lib/dpf/weave:/var/lib/dpf/weave \
  -v /var/run/openvswitch:/var/run/openvswitch -v /etc/openvswitch:/etc/openvswitch \
  -v /usr/bin/ovs-vsctl:/usr/bin/ovs-vsctl:ro -v /usr/bin/ovs-ofctl:/usr/bin/ovs-ofctl:ro \
  -v /usr/bin/ovs-appctl:/usr/bin/ovs-appctl:ro -v /usr/lib:/usr/lib:ro \
  --entrypoint /weave-flow-controller "$weave"
for attempt in {1..30}; do
  if ovs-vsctl br-exists br-dhcp0; then break; fi
  sleep 1
done
ovs-vsctl br-exists br-dhcp0
ovs-vsctl --may-exist add-port br-dhcp0 nic0 -- set Interface nic0 type=internal
ip link set nic0 up
docker restart svpc-weave-dhcp
ovs-vsctl --columns=name,type,ofport,error list Interface
