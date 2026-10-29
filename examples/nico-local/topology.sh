#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Sourced by example workflows after setting example_dir. Remember the rendered
# topology so later enrollment, verification and cleanup use the same host count.
stack_file=$example_dir/output/stack.yaml
if [ -f "$stack_file" ]; then
  configured_count=$(awk '/^  nico-local-dpf-host-[0-9]+:$/ {count++} END {print count+0}' "$stack_file")
else
  stack_file=$example_dir/vm.yaml
  configured_count=2
fi
NICO_LOCAL_HOST_COUNT=${NICO_LOCAL_HOST_COUNT:-$configured_count}
case "$NICO_LOCAL_HOST_COUNT" in
  [1-7]) ;;
  8)
    # Preserve management of old stacks; fresh topologies need a CP NIC slot.
    [ -f "$example_dir/output/stack.yaml" ] || {
      echo 'NICO_LOCAL_HOST_COUNT must be an integer from 1 through 7 for a fresh deployment' >&2
      return 2
    }
    ;;
  *) echo 'NICO_LOCAL_HOST_COUNT must be an integer from 1 through 7 for a fresh deployment' >&2; return 2 ;;
esac
if [ -f "$example_dir/output/stack.yaml" ] && [ "$NICO_LOCAL_HOST_COUNT" != "$configured_count" ]; then
  echo "host count differs from the rendered stack ($configured_count); tear down that stack before changing NICO_LOCAL_HOST_COUNT" >&2
  return 2
fi
export NICO_LOCAL_HOST_COUNT
# Shifts the control plane's published host ports (18443, 18388, 18082,
# 18088) when another service already uses them.
NICO_LOCAL_PORT_OFFSET=${NICO_LOCAL_PORT_OFFSET:-0}
case "$NICO_LOCAL_PORT_OFFSET" in
  ''|*[!0-9]*) echo 'NICO_LOCAL_PORT_OFFSET must be an integer from 0 through 40000' >&2; return 2 ;;
esac
[ "$NICO_LOCAL_PORT_OFFSET" -le 40000 ] || {
  echo 'NICO_LOCAL_PORT_OFFSET must be an integer from 0 through 40000' >&2
  return 2
}
export NICO_LOCAL_PORT_OFFSET
host_numbers=$(seq 1 "$NICO_LOCAL_HOST_COUNT")
# NICO_LOCAL_NVLINK=true puts every host's simulated GB200 tray in one NVLink
# rack with a switch tray that NICo manages through RMS.
if [ -f "$example_dir/output/stack.yaml" ]; then
  if grep -q '^  nico-local-dpf-nvswitch:$' "$example_dir/output/stack.yaml"; then
    configured_nvlink=true
  else
    configured_nvlink=false
  fi
  NICO_LOCAL_NVLINK=${NICO_LOCAL_NVLINK:-$configured_nvlink}
  [ "$NICO_LOCAL_NVLINK" = "$configured_nvlink" ] || {
    echo "NICO_LOCAL_NVLINK differs from the rendered stack ($configured_nvlink); tear down that stack before changing it" >&2
    return 2
  }
fi
NICO_LOCAL_NVLINK=${NICO_LOCAL_NVLINK:-false}
case "$NICO_LOCAL_NVLINK" in
  true) NICO_LOCAL_GPU_HOSTS=${NICO_LOCAL_GPU_HOSTS:-$(seq -s, 1 "$NICO_LOCAL_HOST_COUNT")} ;;
  false) ;;
  *) echo 'NICO_LOCAL_NVLINK must be true or false' >&2; return 2 ;;
esac
export NICO_LOCAL_NVLINK
if [ -n "${NICO_LOCAL_GPU_HOSTS:-}" ]; then
  export NICO_LOCAL_GPU_HOSTS
fi
# The server name RMS installs on the switch tray and NICo verifies on NMX-C.
NICO_LOCAL_NVSWITCH_DNS_DOMAIN=nvswitch.nico-local.test
export NICO_LOCAL_NVSWITCH_DNS_DOMAIN
