<!-- SPDX-License-Identifier: MIT -->
# NICo S-VPC and RDMA commands

These helpers execute the NICo API requests and stock perftest commands used
in the Spark4 demo. Use them after the lab has been installed, enrolled and
provisioned. They do not provision tenants or create RDMA forwarding rules.

Stage the helpers through the managed VM CLI:

```sh
vm cp nico-traffic-api.py nico-local-dpf-nico:/tmp/nico-traffic-api.py
vm cp rdma-traffic.py nico-local-dpf-host-1:/tmp/rdma-traffic.py
vm cp rdma-traffic.py nico-local-dpf-host-2:/tmp/rdma-traffic.py
```

The controller helper uses the lab's existing
`/opt/vmctl-svpc-demo/get-token.sh`; it keeps authentication in memory and
omits it from displayed requests and saved API evidence. Run it inside the
controller VM with sudo:

```sh
python3 /tmp/nico-traffic-api.py create --name my-rdma-demo
python3 /tmp/nico-traffic-api.py assign --host 1 --partition a
python3 /tmp/nico-traffic-api.py assign --host 2 --partition a
```

Each assignment prints the PATCH response, then polls GET every three seconds
and prints state changes until all eight physical attachments are Ready in
the requested partition. Pending identifies new attachments; Deleting identifies
previous attachments being removed. No database updates or forced Ready state.

Inside host 2, prepare the destination and start the server:

```sh
sudo python3 /tmp/rdma-traffic.py prepare --host 2 --phase same --seconds 20
sudo python3 /tmp/rdma-traffic.py server --host 2 --phase same --seconds 20
```

Inside host 1, prepare the source and execute the WRITE:

```sh
sudo python3 /tmp/rdma-traffic.py prepare --host 1 --phase same --seconds 20
sudo python3 /tmp/rdma-traffic.py client --host 1 --phase same --seconds 20
```

Then run `sudo python3 /tmp/rdma-traffic.py result --host 2 --phase same` on
host 2. Require identical `source_sha256` and `destination_sha256` values for
the 65,536-byte payload. The stock perftest payload-file parser did not always
produce the assumed golden pattern in the recorded run; compare the actual
source and destination hashes rather than a fixed golden hash. The helper
also rejects a zero or unchanged destination payload.

For isolation, assign host 2 to partition b, wait for Ready, and repeat prepare,
server, client and result using `--phase cross` and no duration argument. The
client must time out during TCP setup and the complete destination buffer hash
must remain unchanged. This tests a new connection before QP establishment,
not interruption of an established RDMA stream.

Assign host 2 back to partition a and repeat the positive sequence using
`--phase restored --seconds 20`. Verify both payload hashes again.

The Spark4 recording observed packets on the simulated fabric bridges. Captured
packets drove visualization pulses; the cross-S-VPC attempt produced zero new
RoCE packets. These checks establish functional behavior, not hardware switch
performance or Spectrum-X congestion-control fidelity.
