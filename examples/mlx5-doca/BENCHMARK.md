<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Compare software forwarding with DOCA Flow

Both modes use the same three VMs, native mlx5 host PF, peer virtio NIC,
eSwitch model, MAC/IP addresses, MTU and VM resources. The workload measures
plain bidirectional Ethernet forwarding. It does not measure the demo's NAT,
TTL-edit or drop actions, nor predict physical BlueField throughput.

| Mode | Forwarding path |
| --- | --- |
| Software | Device receives into the DPU's Linux network stack; two TC `matchall skip_hw` rules redirect between uplink and host representor. No DOCA application or OVS runs. |
| DOCA | The real DOCA SDK installs two source-MAC rules; the device forwards directly between wire and host PF. The application manages rules/counters and has no packet-forwarding loop. |

Software forwarding explicitly uses `skip_hw`; its TC status must also show
`not_in_hw`. This avoids a Linux bridge silently offloading its learned FDB.
Both modes carry ARP, TCP control/data and UDP, so iperf3 needs no special static
neighbor entries. The four-rule `mlx5-flow-qualify` demo must be stopped first.
Even UDP iperf3 tests require a bidirectional TCP control connection.

## Build and start

From the Spark5 Examples checkout, the normal workflow builds the qualified
DOCA parent, its small benchmark child, and an Ubuntu 26.04 endpoint image with
iperf3. Unchanged parents use the image cache:

```sh
bash examples/mlx5-doca/build.sh
bash examples/mlx5-doca/up.sh
```

Existing VMs retain their old image. To adopt newly built images, stop active
workloads, run `down.sh`, then `up.sh`. The stack now uses
`library/mlx5-doca-benchmark:latest` for the DPU and `mlx5-doca/endpoint:latest`
for host/peer. The benchmark child inherits the same driver and SDK as the
functional demo; the endpoint child only adds benchmarking tools.

## Manual A/B test from VM shells

Open three terminals, SSH into Spark5 in each, and enter one VM per terminal:

```sh
ssh dt-admin@spark5-shared
# Choose one in each terminal:
vm shell mlx5-doca-dpu
vm shell mlx5-doca-host
vm shell mlx5-doca-peer
```

Stop netcat generators and tcpdump, and disable vis network capture before
measuring. Capture work and competing processes can change measured throughput.
Keep CPU allocation, MTU, offload settings, packet size and stream count the same
between modes. You may separately enable vis capture for an illustrative run.

In the **host VM**, keep the standard iperf3 server running:

```sh
iperf3 -s -B 198.18.0.1
```

In the **DPU VM**, first select the software baseline:

```sh
sudo mlx5-flow-prepare --software
sudo tc -s filter show dev ens18np0 ingress
sudo tc -s filter show dev ens18nc1pf0 ingress
```

Both filters should say `skip_hw` and `not_in_hw`. Their packet counters should
increase during testing. Setup records the original promiscuous flags and
restores them when switching away from software forwarding. It removes only
its own filters, and refuses conflicting filters instead of replacing them.

In the **peer VM**, run these tests, one after the other:

```sh
# Single-stream TCP, peer -> host, 30 measured seconds after 3 seconds of warmup.
iperf3 -c 198.18.0.1 -B 198.18.0.2 -t 30 -O 3
# Host -> peer.
iperf3 -c 198.18.0.1 -B 198.18.0.2 -t 30 -O 3 -R
# Four TCP streams; read the final SUM receiver bitrate.
iperf3 -c 198.18.0.1 -B 198.18.0.2 -t 30 -O 3 -P 4
# UDP: offer 100 Mbit/s with 1400-byte datagrams; inspect receiver rate/loss/jitter.
iperf3 -c 198.18.0.1 -B 198.18.0.2 -t 30 -O 3 -u -b 100M -l 1400
```

For machine-readable results, add `-J > software-tcp.json` (use a different
filename per test). Use the final **receiver** bitrate for comparison; UDP's
`-b` is the offered rate, not a measured result. Increase UDP offered rate in
steps while recording loss, rather than treating an unlimited sender as a
measurement of delivered bandwidth.

In the **DPU VM**, switch to DOCA:

```sh
sudo mlx5-flow-prepare
sudo mlx5-flow-bench -l 0-1 -- \
  -r pci/0000:01:00.0,pf0vf-1 -r pci/0000:01:00.0,pf0sf1
```

Wait for `MLX5_BENCH_READY`, then repeat the exact same peer commands. Type
`stats` in the DPU application to inspect both forwarding counters. Type `quit`
before selecting software mode or starting the functional demo again.

The benchmark application is ours, compiled against the real NVIDIA SDK.
Its entire policy lives in the Library's
`library/mlx5-doca/benchmark/build/qualification/benchmark.c`: source MAC
`02:dc:a0:00:01:01` goes to host PF (port 1), and source MAC
`02:dc:a0:00:00:10` goes to wire (port 0), with one counter per direction.
The software implementation is `benchmark/build/mlx5_software.py`; its Linux
commands use standard `tc` and `ip`, not an alternate device implementation.

## Repeatable measurement and saved results

Quit manual DOCA/iperf3 applications first. From the Spark5 Examples checkout:

```sh
python3 examples/mlx5-doca/benchmark.py
```

The runner alternates software/DOCA order across three repetitions, runs the
four cases above, checks native forwarding counters for both directions, and
cleans up its applications and TC filters. The VMs stay running. Options include
`--duration`, `--omit`, `--repeats`, `--udp-rate`, `--mode software|doca|both`,
`--prefix`, and `--artifacts`.

Results under `.artifacts/benchmark/` include each client/server JSON result,
TC/DOCA counters, kernel and CPU information, iperf3 versions, `results.csv`,
and `summary.json` with median/minimum/maximum receiver Mbit/s. TCP retransmits
and UDP loss/jitter remain in the raw results. Interpret differences against
run-to-run variation and the shared Spark5 host's CPU/VM workload.

See [iperf3's manual](https://software.es.net/iperf/invoking.html) for measurement
options and the [TC matchall manual](https://man7.org/linux/man-pages/man8/tc-matchall.8.html)
for `skip_hw` semantics.
