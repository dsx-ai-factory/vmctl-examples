#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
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
if [ -f "$example_dir/output/stack.yaml" ]; then
  configured_hardware=bf3
  if grep -q 'NICO_LOCAL_BF4_PSID:' "$stack_file"; then configured_hardware=mixed; fi
  if [ "${NICO_LOCAL_HARDWARE:-$configured_hardware}" != "$configured_hardware" ]; then
    echo 'Hardware selection differs from the rendered stack' >&2
    return 2
  fi
  NICO_LOCAL_HARDWARE=$configured_hardware
fi
export NICO_LOCAL_HARDWARE=${NICO_LOCAL_HARDWARE:-bf3}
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
# Reject retired topology modes rather than silently launching a different lab.
if [ -n "${NICO_LOCAL_GPU_HOSTS:-}" ] || [ "${NICO_LOCAL_NVLINK:-false}" != false ]; then
  echo 'simulated GPU discovery and NVLink rack mode are no longer supported' >&2
  return 2
fi
