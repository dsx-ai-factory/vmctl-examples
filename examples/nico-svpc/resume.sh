#!/bin/bash
# Restore runtime networking after booting the already-installed dedicated lab.
set -euo pipefail
for node in a b; do
  case "$node" in a) address=10.250.0.1; manager=02:00:00:09:60:81;; b) address=10.250.0.3; manager=02:00:00:09:60:82;; esac
  actual=$(vm shell "nico-svpc-control-$node" -- cat /sys/class/net/ens18np0/address)
  [[ $actual == "$manager" ]]
  vm shell "nico-svpc-control-$node" -- sudo mkdir -p /var/run/dpf/weave/grpc /var/run/dpf/weave/dhcp
  vm shell "nico-svpc-control-$node" -- sudo systemctl start ovsdb-server
  vm shell "nico-svpc-control-$node" -- sudo ovs-vsctl --no-wait set Open_vSwitch . other_config:doca-init=false other_config:dpdk-init=false other_config:hw-offload=false
  vm shell "nico-svpc-control-$node" -- sudo systemctl start openvswitch-switch
  for pci in 0000:01:00.0 0000:02:00.0; do
    vm shell "nico-svpc-control-$node" -- sudo devlink dev eswitch set "pci/$pci" mode switchdev
  done
  vm shell "nico-svpc-host-$node" -- sudo sh -ec '
    for pci in 0000:01:00.0 0000:02:00.0; do
      if test ! -e /sys/bus/pci/devices/$pci/driver; then
        echo "$pci" > /sys/bus/pci/drivers/mlx5_core/bind
      fi
    done'
  vm shell "nico-svpc-control-$node" -- sudo ovs-vsctl --may-exist add-br br-underlay0 -- set Bridge br-underlay0 datapath_type=netdev
  vm shell "nico-svpc-control-$node" -- sudo ovs-vsctl --may-exist add-port br-underlay0 ens18np0 -- set Interface ens18np0 type=system
  vm shell "nico-svpc-control-$node" -- sudo ovs-vsctl --may-exist add-br br-host -- set Bridge br-host datapath_type=netdev
  vm shell "nico-svpc-control-$node" -- sudo ovs-vsctl --may-exist add-port br-host ens18nc1pf0 -- set Interface ens18nc1pf0 type=system
  vm shell "nico-svpc-control-$node" -- sudo ip link set br-underlay0 up
  vm shell "nico-svpc-control-$node" -- sudo ip address replace "$address/24" dev br-underlay0
  vm shell "nico-svpc-control-$node" -- sudo sh -ec '
    mkdir -p /etc/systemd/network
    printf "[Match]\nName=br-underlay0\n\n[Network]\nAddress=%s/24\nConfigureWithoutCarrier=yes\nLinkLocalAddressing=no\n\n[Link]\nRequiredForOnline=no\n" "$1" > /etc/systemd/network/20-svpc-underlay.network
    networkctl reload
    networkctl reconfigure br-underlay0' sh "$address"
  vm shell "nico-svpc-control-$node" -- sudo docker restart svpc-weave-dhcp
  vm shell "nico-svpc-control-$node" -- sudo docker restart svpc-weave-flow
  for attempt in {1..30}; do
    if vm shell "nico-svpc-control-$node" -- sudo ovs-vsctl br-exists br-dhcp0; then break; fi
    sleep 1
  done
  vm shell "nico-svpc-control-$node" -- sudo ovs-vsctl br-exists br-dhcp0
  for attempt in {1..30}; do
    if vm shell "nico-svpc-control-$node" -- sudo docker exec svpc-weave-flow /vpcctl list-vnet >/dev/null; then break; fi
    sleep 1
  done
  vm shell "nico-svpc-control-$node" -- sudo docker exec svpc-weave-flow /vpcctl list-vnet >/dev/null
  vm shell "nico-svpc-control-$node" -- sudo ovs-vsctl --may-exist add-port br-dhcp0 nic0 -- set Interface nic0 type=internal
  vm shell "nico-svpc-control-$node" -- sudo ip link set nic0 up
  vm shell "nico-svpc-control-$node" -- sudo docker restart svpc-weave-dhcp
  vm shell "nico-svpc-host-$node" -- sudo networkctl reconfigure ens18np0
done
