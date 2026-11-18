#!/bin/bash
# Run after weave-demo.py has restored both attachments to partition A.
set -euo pipefail
fixture=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
out=${1:?usage: rdma-overlay.sh EVIDENCE_DIRECTORY}
mkdir -p "$out"
for node in a b; do
  vm cp "$fixture/../../deps/vmctl-library/devices/connectx9/tests/ecpf/buffers.sh" "nico-svpc-host-$node:/tmp/svpc-buffers.sh"
done
run() { local node=$1; shift; vm shell "nico-svpc-host-$node" -- sudo "$@" </dev/null; }
for size in 256 4097 65536; do
  for direction in forward reverse; do
    source=a; destination=b; address=10.26.0.3
    if [[ $direction == reverse ]]; then source=b; destination=a; address=10.26.0.1; fi
    tag=$direction-$size
    for node in a b; do run "$node" bash /tmp/svpc-buffers.sh; done
    run "$destination" timeout 60 stdbuf -oL ib_write_bw -d rocep1s0 -x 1 -s "$size" -n 64 -t 8 -I 0 \
      --mmap=/dev/shm/mock-gpu.bin --payload_file_path=/tmp/destination-pattern.txt \
      > "$out/$tag-server.log" 2>&1 &
    server=$!
    sleep 1
    if ! run "$source" timeout 55 stdbuf -oL ib_write_bw -d rocep1s0 -x 1 -s "$size" -n 64 -t 8 -I 0 \
      --mmap=/dev/shm/mock-gpu.bin "$address" > "$out/$tag-client.log" 2>&1; then
      wait "$server" || true
      echo "RDMA failed: inspect $out/$tag-client.log and $out/$tag-server.log" >&2
      exit 1
    fi
    wait "$server"
    run "$destination" cat /dev/shm/mock-gpu.bin > "$out/$tag-received.bin"
    run "$source" cat /dev/shm/mock-gpu.bin > "$out/$tag-source.bin"
    python3 "$fixture/../../deps/vmctl-library/devices/connectx9/tests/rdma/verify-transfer.py" \
      "$out/$tag-server.log" "$out/$tag-received.bin" "$size" "$out/$tag-source.bin"
  done
done
echo 'PASS: 384 overlay RDMA WRITEs and six destination-buffer comparisons'
