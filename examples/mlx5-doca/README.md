<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Qualify the mlx5 emulator with DOCA Flow

This stack runs the real NVIDIA DOCA Flow SDK against vmctl-library's existing
mlx5 device. Rules execute in that device's packet engine. The default test
stops OVS and uses direct DOCA API calls. There is no new DCA rules engine.

```mermaid
flowchart LR
  peer["mlx5-doca-peer · packet generator"] --- wire["mlx5-doca-wire"]
  wire --- device["mlx5 eSwitch emulator"]
  sdk["mlx5-doca-dpu · DOCA Flow SDK"] -->|programs rules| device
  device --- host["mlx5-doca-host · native host PF"]
  device --- sf["native SF1 in the DPU VM"]
```

The host's only network device is the emulated mlx5 PF. Management uses vsock;
there is no management-network path that can accidentally satisfy packet tests.
The peer's virtio NIC attaches to the wire network. The DPU's separate egress NIC
is for package access.

## Build and run

Use an ARM64 Linux host with KVM. Confirm `command -v vm` matches the daemon
shown by `systemctl --user show vm-daemon.service -p MainPID -p ExecStart`.
Device builds require managed Go 1.26.10 or newer. Build the Ubuntu 24.04 and
26.04 ARM64 parent images first through their normal Library workflows.

For this development branch, place the `vmctl-library` and `vmctl-examples`
checkouts beside each other and use `codex/dca` in both. Both `build.sh` and
`vm.yaml` deliberately use that sibling Library source, including the changed
emulator. The recorded Examples Library pin includes these DOCA changes; keep
the sibling checkout aligned with that pin.
If using another checkout layout, adjust the existing `devices.eswitch.build`
path and `build.sh`'s Library path together.

From the Examples repository:

```sh
bash examples/mlx5-doca/build.sh
bash examples/mlx5-doca/up.sh
python3 examples/mlx5-doca/verify-flow.py --vendor --artifacts examples/mlx5-doca/.artifacts/vendor
python3 examples/mlx5-doca/verify-flow.py
```

Expected final markers are `MLX5_DOCA_VENDOR_PASSED` and
`MLX5_DOCA_FLOW_PASSED`. The vendor check runs the unmodified SDK's
`flow_switch_single` sample, delivering packets to both host PF and SF1.
The focused workload checks:

| UDP destination | Action | Observable result |
| --- | --- | --- |
| 10001 | Forward to host PF | Three unchanged packets |
| 10002 | Drop | Zero delivered packets; DOCA counter increases by three |
| 10003 | Rewrite MAC, IPv4 addresses and UDP ports | Source/destination become 203.0.113.10:20003 and 203.0.113.20:20004; valid checksums |
| 10004, IPv4 destination 10.20.0.2 | Rewrite Ethernet addresses and decrement TTL | TTL 64 becomes 63; corrected IPv4 checksum |

It then changes the forwarding entry's output to SF1, removes the entry, and
recreates it. Packet delivery and fresh counters must follow those changes.
The receiver compares entire Ethernet frames with independently built expected
bytes, including checksums. The sender's three frames per case must match exact
DOCA packet and byte counters; the harness allows their asynchronous refresh.
Logs and captures are saved under `.artifacts/flow/`.

For a disposable acceptance run, `bash examples/mlx5-doca/test.sh` runs the
vendor test, the direct workload twice (including cleanup/resource reuse), and
the optional OVS compatibility check, then removes all three VMs on success or
failure. It owns the `mlx5-doca` stack name.

## Bandwidth benchmarks

Use [BENCHMARK.md](BENCHMARK.md) for iperf3 commands inside the host and peer VMs,
and a same-device comparison between Linux software forwarding and DOCA Flow.
The normal stack includes the benchmark runtime and iperf3 endpoint images.

## Test manually in the VMs

Open three SSH terminals to Spark5. Enter a different VM in each using
`vm shell mlx5-doca-dpu`, `vm shell mlx5-doca-host`, and
`vm shell mlx5-doca-peer`. Run the following commands at the respective guest
shell prompts. Quit an already-running DOCA application before starting another.

In the **DPU VM**, prepare the device and start the SDK application:

```sh
sudo mlx5-flow-prepare
sudo mlx5-flow-qualify -l 0-1 -- \
  -r pci/0000:01:00.0,pf0vf-1 -r pci/0000:01:00.0,pf0sf1
```

Wait for `MLX5_FLOW_READY`. The application accepts `stats`, `sf`, `host`,
`remove`, `add`, and `quit` on stdin. These commands call DOCA Flow directly.
`sf`/`host` change the forwarding output; the automated verifier also supplies
the correct destination MAC when testing SF delivery.

In the **host VM**, observe the incoming packets:

```sh
sudo tcpdump -nn -e -vv -l -i ens18np0 \
  'udp and (dst port 10001 or dst port 10002 or dst port 10004 or dst port 20004)'
```

In the **peer VM**, configure static neighbors because this four-rule demo does
not forward ARP, then send ordinary UDP packets with the installed netcat:

```sh
sudo ip neigh replace 198.18.0.1 lladdr 02:dc:a0:00:00:10 nud permanent dev enp0s3
sudo ip route replace 10.20.0.2/32 dev enp0s3
sudo ip neigh replace 10.20.0.2 lladdr 02:dc:a0:00:00:10 nud permanent dev enp0s3
printf 'forward test\n' | nc -u -w 1 198.18.0.1 10001
printf 'drop test\n' | nc -u -w 1 198.18.0.1 10002
printf 'rewrite test\n' | nc -u -w 1 198.18.0.1 10003
printf 'route test\n' | nc -u -w 1 10.20.0.2 10004
```

Tcpdump should show one forwarded packet, no dropped packet, one rewritten
packet from `203.0.113.10:20003` to `203.0.113.20:20004`, and one routed packet
with TTL 63. Enter `stats` in the DPU application; each counter should increase
by one after its asynchronous refresh. Netcat normally prints nothing. Byte
counts depend on the payload and can differ from the automated raw-frame test.

Type `remove` in the DPU application and send to port 10001 again: no packet
should arrive. Type `add` and repeat: forwarding resumes with a fresh counter.
Finish with `quit` in the DPU application and Ctrl-C in tcpdump.

The four rules are defined in the Library's
`library/mlx5-doca/build/qualification/flow.c`, in `create_case()`. Starting
`mlx5-flow-qualify` installs them. The application is a fixed SDK test workload;
the stack YAML defines topology, and the emulator executes the installed rules.
Changing these test policies currently requires editing that source and
rebuilding the runtime. See [BENCHMARK.md](BENCHMARK.md) for a separate
bidirectional forwarding workload and standard iperf3 bandwidth measurements.

## Visualize traffic and optional OVS demo

Open vmctl-vis and select **File → Open live stack → mlx5-doca**. Enable traffic
capture for `mlx5-doca-wire`, then run the verifier or manual packet commands.
The wire capture shows ingress packets; the host capture shows the rewritten
output. Topology and traffic visualization complement the SDK counters.

For a continuous ping demonstration, switch explicitly to NVIDIA DOCA OVS:

```sh
vm shell mlx5-doca-dpu -- sudo mlx5-ovs prepare
vm shell mlx5-doca-host -- ping -n -i 0.2 198.18.0.2
# Ctrl-C stops ping.
vm shell mlx5-doca-dpu -- sudo mlx5-ovs check-offload --min-packets 5
bash examples/mlx5-doca/verify-ovs.sh
```

`ovs-ofctl` is the upstream Open vSwitch command-line tool. Vendor OVS translates
its rules to DOCA; `mlx5-ovs` only prepares this optional demo and checks native
offload evidence. It is separate from the direct SDK test above. Starting the
direct verifier stops OVS again.

```sh
bash examples/mlx5-doca/down.sh
```

## Coverage boundary

The emulator supports the tested HWS header actions; IPv4 edits remain bounded
to unfragmented packets without options, with at most one VLAN tag. TTL arithmetic
wraps; expired-TTL drop/ICMP policy and longest-prefix routing are not claimed by
this test. DPA/FlexIO program execution and SimX testing are deferred.

Pinned NICo suite results and the distinction between mocked controller tests
and actual device tests live in `vmctl-library/devices/mlx5/QUALIFICATION.md`.
A passing controller unit suite alone does not establish full NICo/HBN hardware
qualification.

Startup cleanup regression checks, without VMs:

```sh
python3 examples/mlx5-doca/tests/test_startup.py
```
