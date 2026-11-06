#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
# DPF owns the service ports and flows; this prepares the native OVS datapath.
set -euo pipefail
root=${DPF_DOCA_ROOT:-}
fail() { printf 'DPF DOCA OVS setup failed\n  problem: %s\n' "$*" >&2; exit 1; }
vsctl() { ovs-vsctl --timeout=15 --no-wait "$@"; }

ovs-vswitchd --version | grep -qi doca || fail 'the installed OVS does not report DOCA support'
for pci in 0000:03:00.0 0000:03:00.1; do
    mode=$(devlink dev eswitch show "pci/$pci")
    [[ $mode == *'mode switchdev'* ]] || fail "$pci is not in switchdev mode"
    steering=$(devlink dev param show "pci/$pci" name flow_steering_mode)
    [[ $steering == *'value dmfs'* ]] || fail "$pci requires kernel DMFS steering"
done

# The stock BFB uses a 64 KiB kernel. Calculate the count from its actual hugepage
# size instead of assuming the 2 MiB pages used by the standalone DOCA image.
size_kib=$(awk '$1 == "Hugepagesize:" {print $2}' "$root/proc/meminfo")
[[ $size_kib =~ ^[1-9][0-9]*$ ]] || fail 'cannot determine the default hugepage size'
required=$(( (1048576 + size_kib - 1) / size_kib ))
pages=$(cat "$root/proc/sys/vm/nr_hugepages")
[[ $pages =~ ^[0-9]+$ ]] || fail 'invalid reserved hugepage count'
if (( pages < required )); then sysctl -w "vm.nr_hugepages=$required"; fi
pages=$(cat "$root/proc/sys/vm/nr_hugepages")
[[ $pages =~ ^[0-9]+$ ]] || fail 'invalid reserved hugepage count'
(( pages >= required )) || fail "expected at least $required hugepages of $size_kib KiB; reserved $pages"

systemctl start ovsdb-server.service
settings=(doca-init=true dpdk-init=true hw-offload=true default-datapath-type=netdev hw-offload-ct-size=0 flow-limit=128)
if systemctl is-active --quiet ovs-vswitchd.service; then
    for setting in "${settings[@]}"; do
        key=${setting%%=*}; expected=${setting#*=}
        actual=$(ovs-vsctl --timeout=15 get Open_vSwitch . "other_config:$key")
        actual=${actual//\"/}
        [[ $actual == "$expected" ]] || fail "running OVS has $key=$actual; expected $expected; stop ovs-vswitchd before changing datapaths"
    done
fi
for setting in "${settings[@]}"; do vsctl set Open_vSwitch . "other_config:$setting"; done
for bridge in ovsbr1 ovsbr2; do vsctl --if-exists del-br "$bridge"; done
for bridge in br-sfc br-hbn; do
    vsctl --may-exist add-br "$bridge" -- set Bridge "$bridge" datapath_type=netdev fail_mode=secure
done
for number in 0 1; do
    port=p$number
    # Use the same mlx5 probe arguments as the vendor OVS CNI.
    devargs="0000:03:00.$number,dv_xmeta_en=4,dv_flow_en=2,probe_opt_en=1"
    vsctl --may-exist add-port br-sfc "$port" -- set Interface "$port" \
        type=dpdk mtu_request=9100 "options:dpdk-devargs=$devargs" \
        -- set Port "$port" external_ids:dpf-type=physical
done
touch "$root/run/dpf-doca-ovs-configured"
systemctl start ovs-vswitchd.service
for attempt in {1..30}; do
    ready=1
    for port in p0 p1; do
        ofport=$(ovs-vsctl --timeout=2 get Interface "$port" ofport)
        error=$(ovs-vsctl --timeout=2 get Interface "$port" error)
        if [[ ! $ofport =~ ^[1-9][0-9]*$ || ( $error != '[]' && $error != '""' ) ]]; then
            ready=0
            last="$port ofport=$ofport error=$error"
        fi
    done
    if (( ready )); then exit 0; fi
    if (( attempt < 30 )); then sleep 1; fi
done
fail "native ports did not become ready: $last"
