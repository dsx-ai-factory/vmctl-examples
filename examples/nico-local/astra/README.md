<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->
# Nico-managed ASTRA checkpoint

`vm.yaml` contains the complete two-host BF4/CX9 ASTRA lab: the existing
FRR ToR, controller, hosts, DPUs, BMCs and both ASTRA plane routers. All 64
ASTRA data links are internal networks owned by this one stack. Deployment
consumes this manifest directly; no topology generator is required. The generic `../run.sh` still
selects the older mlx5 lab and must not be used to launch this profile.

These files record the Spark4 lab and its November 9 and November 11 checkpoints. The main
stack now selects empty installation targets, not snapshots of provisioned
hosts or DPUs. It uses the single `nico-local-dpf` stack
name: applying it to the retained fleet is a replacement operation. An unattended fresh deployment from the exact checked-in pins remains unqualified.
The latest November 11 run rebuilt both stacks with empty target disks and passed
tenant traffic and RDMA payload checks. Recovery steps are recorded below.

## November 13 retained-stack shared-FDB qualification

[qualification-multiport.json](qualification-multiport.json) records the local
CX9 shared-FDB package tested on all 16 cards. The four-plane VXLAN regression
passed 3,836/3,836 packets across all four first-plane orders. All eight rails
then passed bidirectional HTTP/ICMP, 48/48 steady-state full-MTU packets, and
48 RDMA WRITE payload comparisons covering 3,072 writes. BF4 tenant HTTP/MTU
and DPF OperationalReady, 30-second OVS stability, and external FMDS checks
also passed after recovery.

[qualification-no-register.json](qualification-no-register.json) records the
follow-up with both register-based plane heuristics bypassed. All four starting
orders used the correct wires (3,871/3,872 packets, with only the first cold
packet missing); the plane-3 repeat passed 963/963. HTTP, steady MTU, RDMA,
BF4 traffic, and DPF operational checks passed again. The heuristics and their
switches were subsequently removed from source. The cleaned source has local
regression coverage; the physical results refer to the recorded bypass digest.

The run required enabling `esw_multiport` on each CX9 ECPF, repairing duplicate
SF identities with the existing helper, and restoring 16 host BF4 VFs after
reboot. HBN needed its pod sandboxes recreated to rebuild missing service-chain
ports. After a kubelet restart, restarting the SR-IOV device-plugin containers
restored resource advertisement from zero to 44 SFs per DPU. The HTTP probe now
waits for both local listeners before testing the network.

These are retained-stack functional results using source changes that were uncommitted at test time.
They do not qualify fresh deployment, persistent boot configuration, the full
upstream physical suite, isolation, throughput, or GPUDirect RDMA. The static
stack's published device pins have not been changed to this local package.

## November 11 fresh-stack qualification

Both stacks were destroyed with their volumes and recreated. Both hosts passed
Scout discovery and machine validation, installed the 3.322-GB tenant image, and
booted from disk. Nico created eight physical SpectrumX attachments per host;
all eight rail addresses came from DHCP without manual attachment or address
repair. The NVLink rack reached Ready through its normal lifecycle.

The checked-in probes passed:

- `verify-traffic.py`: bidirectional HTTP and 1500-byte ICMP on all eight rails.
- `verify-steady.py`: 48/48 full-MTU packets after convergence, with zero loss.
- `../verify-tenant.sh`: bidirectional BF4 tenant-path HTTP and full-MTU ICMP.
- `verify-rdma.py`: 48 payload comparisons and 3,072 RDMA WRITEs, covering all
  eight rails, both directions, and 256/4097/65536-byte messages.
- `verify-dpf.sh`: both DPUs OperationalReady, OVS stable for 30 seconds, and
  external FMDS connected.

`qualification.json` records the current BF4/CX9 digests and preserves the
November 9 results separately. The run used Nico source `fa43eaef`, the ARM/KVM
staging fixes, and the installed-DPU GRUB menu fix now included in this example.
The tenant image supplies stock perftest with mmap and payload-file support.

This is functional qualification, not a full upstream Weave suite or an
unattended exact-commit deployment. Unchanged base images were reused after
external download failures. Controller first boot required rerunning the packaged
bootstrap after an API restart race, and the tenant launcher required a fresh
token after its long discovery wait. Tenant-image downloads took about 20 minutes
per host with substantial TCP retransmissions. Throughput, third-host isolation,
GPUDirect RDMA and xPlane maintenance remain unqualified. No new vendor binary
patch or device change was needed during these traffic tests.

## Earlier November 11 recovery checkpoint

Both hosts installed the actual 3.322-GB tenant image and booted from disk.
Both BF4 DPUs ran local build 7,
`sha256:500b1292e7a1041ded10cdc5375c23e884e953d4b01ecbeb522d9a254990713b`.
The official drivers reported active native shared-FDB multiport mode on both
ports of both DPUs. All four HBN BGP uplinks established; the temporary p0-only
route preference was removed. All 16 Weave attachments reached phase 2.

The source `verify-traffic.py` passed bidirectional HTTP and 1500-byte ICMP on
all eight rail pairs. Cold forward pings had startup delay and 40–57% loss;
a follow-up warm run received all 320 packets with zero loss. Host 2 also passed
16 separate 1-MiB BF4 TCP transfers and a 32-MiB transfer in 11.129 seconds.
The PXE publisher now normalizes public artifact permissions after metadata
creation, fixing HTTP 404 responses for root-owned mode-0600 tenant images.
The BFB lifecycle regression covers this restrictive-permission input.

These are custom functional checks. RDMA, isolation, GPU direct memory,
throughput targets and xPlane maintenance were not qualified on this build.
The November 9 RDMA results below are historical. `qualification.json` preserves
those earlier build identities under `historicalNovember9`. The static image tags and Nico source pin do
not reproduce every update used in this recovery run; local Core companion
changes are also required. No public publication of build 7 or successful
unattended exact-pin deployment is claimed.

## Topology and placement

Each of two tenant hosts and its DPU share eight four-plane CX9 boards. Each DPU
has 32 CX9 PCI functions, all in domain zero; BF4 occupies bus `03`. The CX9 buses
are `01`, `02`, `04`, `05`, `07`, `08`, `09`, and `0a`. `placement-nics.json` records
all 32 expected interfaces for each host, including the DPU serial, group,
physical port and underlay allocation. Only plane zero reserves each card's IP.
Keep the host's existing primary BF4 boot interface when adding these entries
through Nico's expected-machine API.

Requires the configurable placement and per-device Weave underlay changes in
[Nico fork MR #1](https://github.com/acwrenn-nv/infra-controller/pull/1), and the
BF4/CX9 devices in [library MR #43](https://github.com/NVIDIA/vmctl-library/pull/43)
plus its SF pause-read and bounded-logging fixes. Image hashes in
`qualification.json` identify the tested local builds, not public registry images
or a claim that the MR head was rebuilt and deployed.

The runtime also needs NVMe primary disks (`disk_model: nvme`), explicit
multifunction placement beyond 13 functions, and `pkg/device/firmware` in its
embedded device SDK. Current Core main alone does not supply all these
prerequisites; qualification carries the NVMe work from Core PR #317 plus
SDK, preview-state migration and multifunction preflight fixes.

## Factory flash initialization

Before creating expected machines, `enroll-fresh.sh` runs
`bmc/initialize-firmware.py`. The helper programs empty BF4 model stores with the
pinned bundle served by the controller's media endpoint. `bmc/factory-firmware.json`
records the component offsets, versions and hashes from the BMC PLDM parser's
successful structural audit of that exact bundle. The helper verifies the full
bundle and each component, then uses the authenticated BMC shim's firmware stage
and activation commands. Existing matching active firmware is left intact;
other existing selections require an explicit update.

This initializes modeled flash data; no vendor firmware instructions execute.
It must precede enrollment because empty stores correctly report version 0.0.0,
which makes Nico reject DPF provisioning through Redfish. The daemon and BMC
image therefore both need the firmware bridge. A later image rebuild must use
the staged updated shim sources; updating a running BMC alone is not a clean
image qualification.

## Fabric correction

The same `vm.yaml` defines two ARM64/KVM plane routers, each with a management NIC and 32
fabric NICs. It retains the lab's Ubuntu image reference; pin a built image before
claiming a reproducible cold deployment. It requires the expanded vmctl NIC-slot
support and AAVMF at the manifest path.

`configure-fabric.py HALF` runs as root inside the corresponding router, with
Python 3, PyYAML, netplan, iproute2 and systemd available. HALF is 0 or 1. It writes
netplan and installs `nico-astra-plane-routing.service`. The service creates four
routing namespaces, moves the fabric interfaces into their respective plane,
and configures /31 gateways and forwarding. Each router covers four cards per
host; cross-router/card connectivity is not part of the paired tests below.

Never bridge the four planes of a card together. Flooding an ARP request back
through another plane causes OVS to learn its own underlay MAC externally and
drop replies. Give each card's gateway the same MAC in all four isolated planes:
xPlane may select a different egress plane from the one used for ARP resolution.
The script does both. On Spark4, the packaged bootstrap passed a fresh deployment
and reboot check: all 64 links retained their plane isolation, 9216-byte MTU,
gateway MAC and /31 address. Tenant traffic qualification remains separate.

## DPF and boot configuration

The run used official DPF v26.8.0 and
`bf4-os-doca-bundle-3.3.0-1000_26.01_ubuntu-24.04_64k` BFB. Vendor agents and
controllers were not patched. Local configuration needed:

- 9216-byte BF4 uplink service MTUs and representors; tenant interfaces remain
  1500. `uplink-mtu.patch.json` is the guarded JSON patch used on the
  `nico-bf4-astra` DPUDeployment. It deliberately rejects unexpected input.
- 4096 two-MiB hugepages per DPU (8 GiB); 24 GiB RAM per DPU, 8 GiB per tenant,
  and 32 GiB for the controller. Controller provisioning limits were raised to
  4 GiB. Check aggregate host capacity before allocating the fleet: Spark4 needed
  additional temporary swap during installation. The example does not add swap.
- BF4 external-host controller 1 in the typed intercept inventory (`c1pf0`),
  matching the device's devlink identity; fourteen VF endpoints are retained.
- DHCP's PXE server address, working HTTP boot/media lifecycle, DPF seed
  configuration, registry trust and DPU management routes.
- Nico's image disk stays `/dev/sda`. The lab's host firmware installer explicitly
  translates it to `/dev/vda`; changing Nico's selection to `/dev/vda` is rejected.
- Supported Nico service-sync release after service-chain updates; do not force
  readiness, finalizers or database state.

## Derived BF4 installer and first boot

The custom controller image builds a simulation-specific BF4 installer after
normal image-cache lookup. `controller/installer/build/` owns every customization
input. The original vendor ISO is verified against `controller/media.json`;
its kernel and OS payload are retained. A deterministic initramfs overlay adds
`bf.cfg` and the `bfb_modify_os` hook, and xorriso preserves the vendor boot
configuration in a separate `-vmctl-<input-hash>.iso` artifact. A provenance JSON records the
vendor checksum, customization input checksums and derived ISO checksum. The
build also exports the media and manifest under `output/installer-media*`. Each
customization revision gets a distinct URL so DPF cannot reuse a stale ISO.

The hook uses Python from the newly installed OS, since the installer initramfs
ships an incomplete standard library. Before the installer's final reboot, it corrects the PL011 UART address,
configures the MAC-bound OOB interface and hugepages, and enables managed SSH
through vsock. It reads the VM's public management key from its attached vmctl
config drive at install time; no per-machine keys are baked into the image.
It also preserves DPF's separate seed inside the installed filesystem so the
original vmctl config drive cannot displace DPF's first-boot configuration.
Seed discovery probes filesystem labels directly because the installer chroot
does not have the initramfs's udev database. It loads the installed kernel's
ISO9660 driver before mounting DPF's seed media.
Missing or ambiguous seeds stop installation instead of reporting success.

The controller's Kubernetes configuration helper retries connection-refused
transport failures for up to two minutes during first-boot API restarts.
Configuration and admission errors remain terminal, including immutable
DPUFlavor failures.

Build with `controller/build.sh` as described below, then deploy a fresh stack
and enroll it with `enroll-fresh.sh`. The installed DPUs should become reachable
through `vm shell` without interactive GRUB rescue. `bootstrap-installed-dpu.py`
is retained only for diagnosing older, uncustomized installations; it is not a
step in the derived-installer workflow.

After both agents are installed, apply the guest runtime configuration and
initialize the empty CX9 flash selections. The full signed MFT image must have
SHA-256 `a03190a904f2b46428871d5df69b3cc570077fc7e06899ca330221755f77e22b`
and size 67,108,864 bytes. Its version is `82.48.1886`; the firmware catalog pins
the distinct payload emitted by MFT, which is not a standalone MFT input image.

```sh
for node in 1 2; do
  vm cp examples/nico-local/astra/configure-dpu-runtime.py "nico-local-dpf-dpu-$node:/tmp/configure-dpu-runtime.py"
  vm shell "nico-local-dpf-dpu-$node" -- sudo python3 /tmp/configure-dpu-runtime.py
done
python3 examples/nico-local/astra/initialize-cx9-firmware.py \
  --image "$CX9_FIRMWARE_IMAGE" --output /tmp/nico-cx9-factory
vm restart --force nico-local-dpf-dpu-1
vm restart --force nico-local-dpf-dpu-2
```

The firmware helper verifies the full image, board MACs, and PSIDs, preserves
matching versions, and rejects unexpected existing releases. It stops both DPU
agents before programming up to four cards concurrently; the required resets
load the selected metadata and start those agents again. The model retains and
verifies the transferred bytes without executing vendor firmware. If a transfer
fails, inspect the evidence and resolve it before resetting or resuming the agents.
The runtime helper pins kubelet to the OOB address before enabling isolated NAT,
retains service/API routes using the same `oob_net0` netplan ID as DPF, and
configures the lab registry and loopback CNI. NAT DHCP does not supply DNS or
search domains; OOB DHCP supplies lab DNS. The controller configures DPF CoreDNS
to forward external names to `192.168.51.206`.

After DPF has finished SF initialization, check the factory SF identities before
running the tenant tests:

```sh
for node in 1 2; do
  vm cp examples/nico-local/astra/repair-sf-identities.py "nico-local-dpf-dpu-$node:/tmp/repair-sf-identities.py"
  vm shell "nico-local-dpf-dpu-$node" -- sudo python3 /tmp/repair-sf-identities.py
done
```

This guarded recovery handles duplicate factory MACs observed when DPF retains
temporary `eth*` names across auxiliary-device rebinds. It verifies the actual
auxiliary device, including interfaces already moved into a CNI namespace, and
records the original state under `/var/lib/vmctl-lab`. It leaves unique addresses
unchanged and refuses unrelated devices. This remains a provisioning workaround;
it does not modify the vendor agent or claim a device-model fix.

Before tenant provisioning, run the ASTRA health wrapper:

```sh
bash examples/nico-local/astra/verify-dpf.sh
```

It selects the official CNI installer image from the pinned DPF release and
requires both DPUs to remain OperationalReady with healthy services and external
FMDS connectivity. The generic check’s legacy OVS-CNI image default does not
match the official DPF v26.8.0 installer.

## BMC build and static deployment

BF4 BMCs expose the native mock directly on port 443, so DPF certificate setup
and ISO downloads share the same trust store. The compatibility proxy remains
for other DPU profiles. That proxy terminates DPF client TLS and authenticates forwarded requests to
the local mock with `NICO_LOCAL_BMC_UPSTREAM_PASSWORD`. The launcher defaults to
the public disposable lab credential used by `seed-credentials.sh`. Only verified
`admin` or `root` client certificates may use this bridge; current trust and TLS
enablement are checked on every request. The proxy does not read the BMC account
file. If the lab credential is customized, configure the same value here.


`bmc/source.json` pins the upstream archive and SHA-256. `bmc/astra-bmc.patch`
contains the complete BMC prerequisite stack used in the retained lab: ASTRA
CX9 inventory and cage names, EastWestControlEnabled, HostManagementNetworkAccess,
boot-order/media lifecycle, BF4 firmware/PSID handling, resets, and persisted
certificate/security state. It applies to that clean archive with zero fuzz;
it does not depend on other patches in a workstation directory. Its Rust tests
are included and run inside `bmc/Containerfile`. The DPU proxy's certificate
implementation and TLS tests are also included in the example source.

This example intentionally builds the tested BMC mock snapshot, separate from
the library's newer `vm-bmc-mock` adapter. The generic library BMC recipe remains
unchanged. Moving these capabilities to that adapter can be a later change; it
must preserve the tested Redfish and boot contracts.

On an ARM64/KVM build host, enter the composed source workspace, then stage and
build the example-owned BMC parent and child. Source staging downloads and checks
the pinned archive before image cache lookup; compilation stays in the image
recipe. These commands build local artifacts and do not publish them:

```sh
./source-workspace -- bash
astra="$PWD/examples/nico-local/astra"
namespace=nvcr.io/0494871591892252/devtech-core
python3 "$astra/bmc/stage.py" --output "$astra/output"
vm image build --arg bmc_cpu_model=host \
  -t "$namespace/nico-astra-bmc-base:local" "$astra/output/base/build"
vm image build --arg nico_bmc_arch=aarch64 \
  -t "$namespace/nico-astra-bmc:local" "$astra/output/bmc/build"
vm image build --arg nico_host_arch=aarch64 \
  -t "$namespace/nico-host-target:mr11-3f7818d" "$PWD/examples/nico-local/host/build"
vm image build -t "$namespace/nico-dpu-target:mr11-3f7818d" \
  "$PWD/examples/nico-local/dpu-target/build"
```

`deploy.sh` stages and builds BF4/CX9 from the composed workspace's pinned
library and Core sources before starting the stack. It records these builds
under the manifest's existing local tags, replacing older local packages.
Running machines must be recreated to use the new packages. No registry
publication is performed.

`controller/build.sh` stages the library controller layers using the Nico fork
revision in `controller/source.json`, the checksum-pinned official DPF v26.8.0
chart, the lab and RMS layers, and the final ASTRA configuration. The final
layer installs checksum-pinned Kamaji 1.4.0 and its CRDs, as selected by the
official DPF release; Helm is required on the staging host. The final layer
waits for successful admission dry runs before upgrading Kamaji, because
service routing can lag Kubernetes readiness after an image boots. The operator
configuration explicitly selects zero-trust mode for Redfish provisioning.
An existing first-boot configuration hook restores ASTRA settings after the
generic topology writer, before the Nico API starts, including on reboots. It compiles
inside image recipes, with normal cache lookup. The Scout image retains the
library's simulated-GPU substitutions, rebased onto this Nico revision, and
includes its unmodified `mlx-firmware-supervisor` binary alongside Scout.
Supply the two unchanged BF4
media files listed in `controller/media.json`; staging rejects other checksums.
The generic lab layer also builds its explicit BF3 compatibility payload, while
ASTRA enrollment selects the BF4 ISO. The vendor CNI image is imported by its
pinned digest using the library's stock exporter.
The Core image builder uses 64 GiB RAM and four CPUs so compilation leaves
headroom for its local Kubernetes registry. Later controller layers and the
deployed controller use 32 GiB and 16 CPUs, so Kubernetes can schedule the
complete control plane during each build and boot.

```sh
# On Spark4, inside the composed source workspace:
bash examples/nico-local/astra/controller/build.sh /path/to/bf4-media
# Resolve all artifacts first, then replace ONLY the two example stacks:
bash examples/nico-local/astra/deploy.sh --replace
```

BF4 and CX9 packages embed the checksum-pinned FlexIO CP application library
at build time. Fresh deployment needs no per-device file imports.

The manifest stays static. `deploy.sh` first stages the GPU and power-control
device modules with the composed workspace’s pinned Core source under
`output/devices`, making their local Go dependencies self-contained. This also
supports a runtime whose embedded SDK still uses the older module namespace.
It then configures the two routers from
`configure-fabric.py`, then the routed PXE/API and service uplinks using the
existing example helpers. The new recipes and deployment helper are under
qualification; their presence is not evidence of a successful cold run.

For a fresh stack, register the NVLink rack, eight underlay segments and both
expected machines through the example's existing admin workflow:

```sh
bash examples/nico-local/astra/enroll-fresh.sh
```

Each host is created with all 32 CX9 placements and its primary BF4 boot interface
in its initial request. This fresh-only wrapper stops on an error and does not
overwrite existing enrollment. It uses the new controller's ordinary admin job;
no credentials from the old lab are required. Live qualification is pending.

For an explicitly authenticated Core RPC session, the placement helper also
supports direct creation and updates:

```sh
# Set this to an authenticated grpcurl argv prefix, using certificate FILE
# paths, optionally through vm shell / kubectl exec. No credential plaintext.
export NICO_ASTRA_RPC_COMMAND='["grpcurl", "-cacert", "/path/ca.crt", "-cert", "/path/client.crt", "-key", "/path/client.key"]'
python3 examples/nico-local/astra/enroll-placement.py --create \
  --endpoint nico-api.nico-system.svc.cluster.local:443
```

`--create` fails if the expected machines already exist. Omitting it updates only
the host-interface field on the two existing expected machines, retaining each
primary boot interface. Both paths create/verify the eight underlay segments
and verify 32 placements per host. The script does not issue admin certificates
or read Vault/BMC credentials. It uses the public factory defaults only when
creating this fresh lab's expected machines. After DPF and host ingestion finish,
use the ASTRA tenant wrapper:

```sh
bash examples/nico-local/astra/configure-tenant.sh
```

It creates or reuses the site's `nico-local-astra` Spectrum-X partition and
requests eight physical CX9 attachments on each instance, in addition to the
BF4 tenant interface. Before allocation, the shared example launcher reads each
host's `VM_SSH_AUTHORIZED_KEY` using `vm inspect`, verifies that the hosts share
one Ed25519 public key, and registers it as a NICo SSH key in a site-synchronized
key group. It passes that group in each instance's `sshKeyGroupIds`; private
management keys stay with vmctl. This applies to both the ordinary NICo and
ASTRA profiles. The group authorizes NICo's serial console. For guest SSH, the
launcher also supplies minimal cloud-init user-data with the same public key
for `vm` and the image's default account. It persists the public key in
`/etc/vm/environment` for later vmctl guest boots. NICo delivers this through
FMDS using the existing OS image; no image rebuild is needed.

The API helper reuses the same public key and group. For matching existing
instances, it adds a missing management group while preserving other SSH key
groups. The full launcher checks provisioning/admin routes and expects free
hosts; release old instances and let NICo finish cleanup before using it for
fresh allocation. Existing instance user-data is preserved. Changing it requires
a fresh cloud-init run inside the guest; adding a key group alone does not
populate guest authorized_keys. Verify guest SSH separately after provisioning.

The generic tenant launcher does not request these
attachments. Existing instances must match all requested attachments; the
wrapper refuses mismatches rather than replacing them. The controller supplies
the `dpa-vni` pool `1024600–1024699`, separate from its ordinary VNI pool, and
preserves an existing site's pool configuration. This replaces the retained
run's separate allocation script and hard-coded partition UUID.

The profile uses the same 32 placement entries per DPU in `placement-nics.json`.
BMC inventory contains each board's plane-zero MAC. The device parameters retain
46 VFs, 45 SFs and the firmware identities from the working lab. Tenant disks
and DPU disks start empty; NICo/DPF must perform installation. No credentials,
installed guest disks or generated certificates are included.

## Retained-lab probes

With `vm` available on the VM host and managed shells working on both installed
tenants, run from the workstation:

```sh
NICO_ASTRA_VM_HOST=spark4 python3 examples/nico-local/astra/verify-traffic.py
NICO_ASTRA_VM_HOST=spark4 python3 examples/nico-local/astra/verify-steady.py
```

The probes use `nico-local-dpf-host-1` and `nico-local-dpf-host-2`, match the fixture MACs and discover addresses in each expected overlay rail from
the native Weave DHCP leases.
They do not create attachments, force addresses or add forwarding rules. The
traffic probe starts temporary HTTP listeners on port 18081 and removes its
listeners on exit. Run it serially; it owns those unit names. The steady probe
requires all 48 full-MTU pings to succeed after ARP convergence.

All eight pairs passed bidirectional HTTP and ICMP. A separate steady check
passed 48/48 full-MTU pings with no loss. The BF4 tenant path also passed
bidirectional HTTP and full-MTU ping using `../verify-tenant.sh`. These are custom
functional probes, not a rerun of the [upstream Weave suite](../../weave/README.md).

## Historical November 9 RDMA WRITE checkpoint and remaining gaps

The later `parser-fields-20261109` build passed 48 payload comparisons covering
3,072 RDMA WRITEs: eight rails, both directions, 256/4097/65536-byte messages,
and 64 iterations per case. The same run passed CX9 and BF4 HTTP/full-MTU ICMP.
`qualification.json` records those local device digests. The library source pin
now includes the parser/allocation changes plus the merge from main; that merged
head has passed local tests but has not been deployed to this fleet.

Run the packaged probe **on Spark4**, from a checkout with the library dependency
initialized, against the already provisioned tenants:

```sh
python3 examples/nico-local/astra/verify-rdma.py --output /tmp/nico-astra-rdma-proof
```

This requires the lab's existing `/opt/nico-test-perftest/run` executable on both
tenants: the ARM64 `ib_write_bw` bundle with mmap and payload-file support. The
probe does not install it. The runner discovers RDMA devices by their netdev MAC and verifies RoCE v2 at
GID index 1; DHCP destinations are discovered from the installed guests. Run serially; it owns the named temporary
buffers and pattern files. Logs and proof buffers remain in the output directory.
The payload verifier comes from the pinned library's CX9 RDMA tests. The packaged runner passed the fresh November 11 run described above; the
original runner was used for the historical November 9 results.

Eight sequential five-second 64-KiB WRITE samples averaged 65.19 Mbit/s with one
QP. This is not eight concurrent rails or aggregate bandwidth. The physical
300-Gbit/s requirement failed, as accepted for emulation; no causal speedup is
established by this single pass. A later, excluded refill experiment passed the
same payload checks but demonstrated no throughput gain.

Recovery required devlink corrections for duplicate SF MACs, a Weave pod restart
and DHCP renewal. The durable fix remains unresolved. All 34 DPU cluster pods
were Ready afterward; DPF still reported OperationalReady false with older
noncritical pod warnings. HBN retained a temporary primary-uplink preference.

Third-host isolation, ACLs, GPU direct memory, RDMA READ/SEND/atomics and BF4
secondary-uplink redundancy remain unqualified. The static stack, BMC/controller recipes, and deployment helpers are packaged;
the complete clean provisioning workflow still needs qualification before a
reproducible fresh-deployment result can be claimed. No upstream physical suite rerun is claimed.

## Migrating an existing two-stack installation

The combined manifest preserves machine names and the 64 data-link names.
It changes ownership of the two plane routers and their networks from
`nico-astra-fabric` to `nico-local-dpf`; it does not change routing or add FRR
instances. The existing `nico-local-dpf-tor` continues to provide FRR services.

An existing two-stack deployment cannot be adopted by ordinary `vm stack up`:
vmctl rejects resources owned by another stack. Do not run `deploy.sh --replace`
to migrate a provisioned lab: that option intentionally destroys its machines
and volumes. Use a supported ownership migration when available, or deploy the
combined example as a fresh lab. Retain the protected snapshot for recovery.

To compare REST transport paths without issuing mutations:

```sh
python3 examples/nico-local/astra/diagnose-rest-path.py \
  --forwarded-url http://127.0.0.1:28388/v2/org/ncx/nico/site \
  --direct-url http://CONTROLLER_SERVICE_IP:8388/v2/org/ncx/nico/site
```

Select the same read-only resource on both paths. Without authentication, a
401 response tests transport reachability only. For authenticated comparison,
pipe a short-lived token from the normal issuer and add `--token-stdin`. Tokens
travel over stdin, not process arguments, and results contain only exit codes,
HTTP status and timings. The command does not capture packets, replay writes,
change forwarding, or establish a root cause.
