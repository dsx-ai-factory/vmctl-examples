<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: MIT
-->

# NICo DPF bare-hardware lab

The default NICo v2.4.3 release selects DPF v30.0.0. By default the lab provisions BF3 DPUs over [RShim](rshim/README.md) using the checksum-pinned
NVIDIA BlueField bundle. Preparation fetches the bundle or verifies a cached
copy. It creates a blank target disk for each DPU and skips the custom DPU OS
build. Remove any old `NICO_LOCAL_BFB_MODE=repository` setting.

The host and DPU management VMs use the library's BMC Mock. In the default profile each DPU BMC
controls its own DPU and exposes a BlueField-3 Redfish endpoint. The BMC
runs the NVIDIA RShim daemon on a virtual PCI function. DPF sends its
installation request to the DPU BMC, which verifies the bundle and passes
it and the DPF-generated configuration to `bfb-install`. The installed DPU
runs the stock Ubuntu BFB. Firmware inventory is modeled.

Unset `NICO_LOCAL_DPU_BMC=stock` and `NICO_LOCAL_DPU_BMC_FIRMWARE` from
older configurations. No BlueField BMC firmware package is needed.
Use the pinned vmctl runtime with native ARM64 KVM.

A prepared NICo/DPF control plane, an FRR ToR, and three modeled systems on
Spark: each has a tenant host, an ARM64 DPU, and two BMCs. Hosts and DPUs start
with empty disks and use native discovery, provisioning, and tenant allocation.
The supported deployment is native ARM64/KVM with the unified mlx5 device,
vendor DOCA OVS, stock HBN 3.4.0, and the unchanged vendor OVS CNI.

The HBN 3.4.0 image calls `killall` after rotating NVUE logs but lacks the
executable. On both board types, kubelet starts a timer that checks for new
HBN containers every 30 seconds. When `killall` is missing, the lab adapts
the three NVUE post-rotation hooks in the container's writable layer. They
verify the PID file against the running process name and send SIGHUP only
to that rsyslog daemon. The image and AppArmor confinement stay intact.

Before tenant allocation, the example adds the current stack public key to
the `vm` user's cloud-init configuration on the NICo tenant OS definition.
It preserves unrelated keys. Existing instances need separate key rotation.

The native mlx5 uplinks are named `p0` and `p1`. The device connects both
uplinks directly to the fabric. The DPU image selects DMFS kernel steering
before switchdev and initializes vendor OVS with DPDK/DOCA enabled. NICo owns
the flavor, DPF/SFC own service chains, and HBN owns tenant routing. Bootstrap
and OOB virtio links remain in the tested topology.

Each DPU starts with a blank 32 GiB disk. The three-host renderer uses
1 vCPU and 8 GiB per host, 8 vCPUs and 16 GiB per DPU, and 16 vCPUs and
32 GiB for the control plane. Preparation stages the ARM64 control-plane
recipe with the stock bundle and tags it as `nico-local-dpf/control-plane:latest`.

## Run

Install `vm` from the [pinned core](../../deps/vmctl) or a version that includes
[vmctl #394](https://github.com/dsx-ai-factory/vmctl/pull/394). Updating the
submodule alone leaves the installed client and host rules unchanged. Run
setup from the lab user's account, including after an upgrade.

```sh
sudo vm host setup --apply --build-tools --device-builds
vm setup
vm doctor
command -v vm
systemctl --user show vm-daemon.service -p MainPID -p ExecStart
```

Confirm that `vm doctor` reports working KVM and the client and daemon paths
match before starting VMs.

### Check KVM access on ARM64

Host setup installs udev rules that preserve the user's `/dev/kvm` ACL during
VM creation and teardown. Without them, QEMU on ARM64 can fail to reopen
`/dev/kvm` and report a scratch VCPU or host CPU feature error even when
`vm doctor` sees KVM. No change to device mode or group membership is needed.

On systemd 255 (Ubuntu 24.04), extra udev tags on `/dev/kvm` beyond `seat` and
`uaccess` can still trigger the race on the first VM event after a rules reload.

Run this smoke test as the unprivileged lab user. Each iteration starts a
paused VM with KVM and immediately quits. For an ACL-only check,
use an account outside the device's group and confirm that its named ACL
grants read and write access. Membership in the device's group can hide
the regression. Leave existing group memberships and permissions intact.

```sh
id -nG
getfacl -p /dev/kvm
(
  tested=false
  for qemu in qemu-system-aarch64 /usr/local/lib/vm/qemu/current/bin/qemu-system-aarch64; do
    if ! command -v "$qemu" >/dev/null 2>&1; then
      echo "Skipping unavailable QEMU: $qemu" >&2
      continue
    fi
    tested=true
    for i in $(seq 1 10); do
      if ! printf 'quit\n' | timeout 15s "$qemu" -machine virt,accel=kvm \
        -cpu host -S -nodefaults -display none -monitor stdio >/dev/null; then
        echo "$qemu failed on attempt $i" >&2
        exit 1
      fi
    done
  done
  if [ "$tested" = false ]; then
    echo "No ARM64 QEMU found. Check PATH and the vmctl QEMU prefix." >&2
    exit 1
  fi
)
```

If you installed vmctl's QEMU under a different prefix, adjust the second
path above. Each available binary must pass all ten starts. If both are
missing, install QEMU or correct the paths and rerun the test.

### Experimental mixed BF4 and BF3 hardware

Set these variables before the normal CNI and lab workflow below. Start with
a fresh stack. The three-host profile assigns BF4 to host 1 and BF3 to hosts
2 and 3. The tenant traffic test spans hosts 1 and 2. Mixed mode requires
at least two hosts. Unset `NICO_LOCAL_HARDWARE` for the all-BF3 default.

```sh
export NICO_LOCAL_HARDWARE=mixed
export NICO_LOCAL_BF4_OS_ISO=https://artifacts.example.org/bf4-os.iso
export NICO_LOCAL_BF4_FW_BUNDLE=https://artifacts.example.org/bf4.fwpkg
```

Replace the example URLs with a BF4 Ubuntu 24.04 64K DOCA installer ISO
and its signed PLDM firmware package for PSID `MT_0000001875`. Both URLs
must be accessible to the lab without credentials. Use the signed
`BF4-DPU_0001_260614.10594610.0` package. The control plane must be able
to download it before enrollment. Rebuild the BMC image on first use.

While host 1 and its DPU are stopped, preparation checks the board PSID
and flash state. For an empty board it checks the package and NIC component
against the SHA-256 pins in `rshim/bf4_firmware.py`, stages the component
through the BMC and activates version `82.48.1628`. It resumes a matching
pending selection, reuses a matching active selection and rejects conflicts.
The BMC must report the expected active image before the DPU starts.

Before enrollment the example adds a zero-trust BF4 flavor and the
`bf4_generic` deployment to the lab site configuration, restarts the NICo
API when the configuration changes, and waits for the BF4 DPUSet.
The BF4 BMC uses Redfish virtual media for the OS and configuration ISOs.
BF3 boards retain the stock RShim path. The virtual BF4 uses the modeled NIC settings
and skips the agent's unsupported NVConfig reset. Both boards use the native
OVS flow limit of 128. Mixed hardware requires a BF4 device build that
rejects combined outer-header and hash-bucket matches on paired uplinks.
Earlier builds can lose cached tunnel traffic on the second uplink.
The mixed profile installs a control-plane systemd timer
(`nico-local-bf4.timer`) that checks the BF4 deployment every 30 seconds.
NICo can reapply its defaults on API startup. The service restores the
lab flavor, selects the telemetry chart version used by BF3 and sets
`serviceMTU` to 9000 for the two physical HBN uplinks only. The BF4
DOCA 3.3 software forwarding path enforces the representor MTU. The
default of 1500 drops large BGP updates even though the peer interfaces
advertise jumbo frames. Other service chains retain their configured MTUs.

Mixed verification checks the current deployment and telemetry template
generations and requires both switch peers to exchange routes and remain
established for at least 60 seconds. These checks run again after control-plane
restart. Inspect `journalctl -u nico-local-bf4.service` in the control-plane
guest if settings fail to converge.

### Export the stock CNI image and run the lab

From the examples repository root, enter the
[source workspace](../../docs/source-dependencies.md) with `./source-workspace bash`.
Run the following commands from that shell.

The default Spark profile requires a native ARM64 host. The command below
uses the [ARM64 lab exporter](../../deps/vmctl-library/library/nico/lab-arm64/build/cni-image/README.md).
For an [amd64 control-plane build](../../deps/vmctl-library/library/nico/lab/build/cni-image/README.md),
use `library/nico/lab/build/cni-image/export-stock.sh` instead. Both exporters
pull the ARM64 OVS CNI image for the DPU.

Before the first run, make sure the lab user can access a running Docker
daemon. The exporter uses `docker pull` and requires an empty output directory.

```sh
mkdir -p .state/ovs-cni
bash library/nico/lab-arm64/build/cni-image/export-stock.sh .state/ovs-cni
```

Run the next two commands each time you start the lab, including after a
reboot or in a new workspace shell. They reuse the exported files. If the
pinned CNI image changes or an export was interrupted, export to a fresh
directory and update the path below.

```sh
export NICO_LOCAL_OVS_CNI_ARTIFACTS="$PWD/.state/ovs-cni"
./examples/nico-local/run.sh
```

`run.sh` prepares the images/lab, enrolls hardware, provisions and verifies
DPF, then configures tenants. An optional argument or `NICO_VERSION` selects
a tag/full commit; the argument wins.

`NICO_LOCAL_DPF_ENROLL_WAIT_SECONDS` sets the per-DPU node-enrollment deadline
(default 3600 seconds). Queries are bounded, progress is
reported periodically and on phase changes, and DPF errors fail early.
`NICO_LOCAL_DPF_WAIT_SECONDS` sets DPU readiness and service waits (default
2700 seconds). The run logs UTC stage timings and each DPU's provisioning
milestones; these are high-level observations, not CPU profiles.
`NICO_LOCAL_VPC_WAIT_SECONDS` bounds each host's discovery and initialization
waits and each tenant resource's readiness wait (default 1800 seconds). DPU
readiness can precede host discovery, so allocation refreshes the REST inventory
until each host appears and finishes initialization before requesting an instance.

For the full test flow, use `test.sh` instead of starting a second run:

```sh
./examples/nico-local/test.sh
```

It runs local regressions, provisioning, host BMC inventory and DPU OS checks, tenant
traffic and control-plane restart recovery. Confirm earlier tests have stopped
before starting another. The lab is retained after success, failure, or interruption
so its state and logs remain available. Remove it explicitly when finished:

```sh
./examples/nico-local/down.sh
```

## Ownership and boot flow

The control-plane build disables optional Rack Manager Service (RMS) through
upstream `setup.sh --skip-rms`; the library does not bundle an RMS image.
This applies to both DPF and PXE provisioning and does not change the NICo pin.

NICo/DPF run pinned upstream software. Go shims under [src/](src/) model only
missing hardware/firmware or protocol-preserving reachability. No fabricated
joins, controller status, installer fallbacks or private shim-to-shim APIs.
The shared BMC image builds the unpatched upstream application with the
[MIT-licensed VM adapter](../../library/bmc/adapter/).

Host firmware chainloads NICo's unchanged ARM iPXE NBP; its embedded script
calls NICo's boot API to select Scout, imager or tenant boot. DPF's Redfish
update selects the pinned BFB and installation configuration. The DPU BMC proxy forwards authentication to BMC Mock on port 8443,
installs the bundle over RShim and reports progress through the Redfish task. The installed OS consumes DPF's seed.
Host BMCs retain the library service on port 443.

Native HBN/NVUE/FRR own routing; DPF/SFC own service chains and Argo owns their
workloads. The legacy NVUE mock is removed from the DPU image. Example-owned packaging is shared
between the main deployment and focused tests:

| Artifact | Hardware accommodation |
|---|---|
| [Stock HBN selection](../../library/nico/lab/build/hbn/configure-site.sh) | Selects vendor doca-hbn 3.4.0 through NICo |
| [OVS CNI image](../../library/nico/lab/build/cni-image/README.md) | Unmodified vendor CNI for native SF ports |

## Images and configuration

Build time prepares controllers, charts, registry content, cluster configuration,
OS artifacts and shims. First boot supplies launch addresses, refreshes
address/time-bound certificates and signed payloads, and starts prepared
workloads. Known lab credentials remain unchanged.

The shared `library/bmc-*` parent includes the pinned mock application. Rebuild
that parent and then the NICo BMC child to adopt this behavior. NICo adds role,
firmware metadata, identity, and network configuration; it no longer supplies a
registry image override or downloads the BMC application at first boot.

The control-plane image mirrors the vendor OVS CNI for compatibility.
DPF v30 installs the plugin through its CNI installer. The readiness check
accepts the v30.0.0 installer or the selected standalone OVS image.
Preparation points DPU CoreDNS at the site resolver. Each simulated BMC
uses the CA certificates enrolled by DPF through Redfish to verify the HTTPS
registry when downloading firmware and configuration. RShim requires HTTPS.
Only the legacy installer media path accepts HTTP because its guest format
requires HTTP URLs. Its configuration transfer is unencrypted and unauthenticated.

The simulated BMC shares one truststore for the registry, HTTPS certificate
replacement, and client authentication. With TLS login enabled, a trusted CA
can issue an `admin` or `root` client certificate for an existing administrator
account. The proxy uses that account's credential to contact the backend.
Only enroll CAs trusted for all three purposes.

SFC and
SR-IOV device discovery use upstream DPF charts without additional sysfs or
socket mounts. Provisioning validates the agent's chart-owned networking and
fails on legacy overrides instead of patching generated workloads. Multus CRD
installation is owned by the upstream Application; provisioning only waits.
The DPU OS configures exclusive RDMA namespaces before kubelet starts, retaining
the upstream CNI chain. This does not establish RDMA traffic support.

An earlier lab deployment depended on live local-cache
overrides for HBN, telemetry, and DPF networking charts after pod TLS failures.
Qualify upstream chart pulls with vmctl's managed passt before treating that
deployment as evidence for this refactor. The E2E also exposed a validator
assumption that only one HBN deployment exists; NICo creates standard and
GB200 owners.

For separate provisioning/verification commands, export
`NICO_LOCAL_OVS_CNI_IMAGE` from the guest file
`/usr/share/nico-local/ovs-cni/cni-cluster.ref`.

The single-node API uses Kubernetes `Recreate` rollout configuration, reapplied
after image-owned Helm upgrades. Its upstream chart source is unchanged.

Treat images like Docker images: explicitly rebuild changed parents with
`vm image build`, then their children. A child never rebuilds its parent.
Each NICo recipe keeps its scripts and assets inside its `build/` directory.
Preparation stages generated binaries, exported disks, and CNI artifacts into
that recipe’s `build/inputs/` before invoking `vm image build`. Their contents
therefore participate in its cache key; a changed parent digest invalidates its
children. Unchanged inputs remain cached. Local edits do not update running VMs.
Preparation verifies the cached NVIDIA bundle in `output/bfb-cache/` against
the pinned SHA-256 before staging it for the control-plane build.

Architecture variants own complete copies of their provisioning files. The
`tests/build-context` check enforces that shared copies stay identical and that
no recipe reads host files outside its build directory. After changing shared
provisioning logic, update each consuming variant.

The management deps image enables Multus. DPU images start with loopback-only
`99-loopback.conf`; DPF installs `00-multus.conf` with its Flannel delegate.
Do not install a competing standalone Flannel CNI configuration.

Each tenant host receives 8 GiB of RAM and each DPU receives 16 GiB. The tenant-host budget includes
the native Scout PXE loader and its in-memory root filesystem.

## Networking and limits

`NICO_SITE_UPSTREAM_DNS=auto` uses the control-plane VM’s DHCP-provided
resolvers for Unbound forwarding. With managed egress, this follows the host’s
resolver through the VM DNS endpoint; it does not select a public DNS provider.
An explicit IP remains supported for deployments that require one.

Admin uses `192.168.49.0/24`; OOB uses `192.168.50.0/24`.
Service VIPs use `192.168.51.0/24`. Image builds install the services and package
BFB, HBN, CNI, and PXE artifacts. Applications are captured at zero replicas.

First boot applies topology from the VM environment through Helm, refreshes
Unbound's DNS forwarders and local records, and waits for its restart. It then
configures the packaged DPU selections and network attachments before starting
API, REST, and discovery. The current DHCP resolver is used when
`NICO_SITE_UPSTREAM_DNS=auto`; build-time resolver addresses are not retained.

Certificate refresh, Vault unsealing, registry trust, and site-agent readiness
are also completed before enrollment. Topology is applied at first boot rather
than validated against a build-time snapshot. Changes to packaged artifacts or
host architecture still require rebuilding the corresponding images.

Hosts have no virtio network attachments: provisioning and tenant traffic use
the native mlx5 host function. The control plane retains its admin attachment
and DPUs retain their OOB management attachments.
The ToR has a fixed pool of **32 DPU-facing ports** (16 dual-link DPU
positions), plus one control-plane NIC and the separate management/egress NIC.
Port pairs `dpu1`/`dpu1b` through
`dpu16`/`dpu16b` attach to persistent `nico-local-dpf-uplink-N` and
`nico-local-dpf-uplink-Nb` networks. Every port has unnumbered BGP/EVPN configured,
including unused ports. The ToR boots without connected DPUs; lab health checks
still require peers for the active DPU inventory.

The generic ToR library supplies FRR, forwarding, route preservation, and a
MAC-based port setup helper. This example supplies port names, MACs, MTUs,
ASN/router ID, peer policy, service integration and egress NAT. Neither the
library image nor switch readiness depends on `NICO_LOCAL_HOST_COUNT`.
The fresh full-lab renderer retains its 2–7 host provisioning limit; spare
switch ports do not automatically provision additional hosts, BMCs or DPUs.

Connect additional DPUs to unused port networks, or remove their attachments,
while retaining the ToR and its networks. For stack-managed DPUs, update their
own stack definitions and use `vm stack up`; the ToR definition must remain
unchanged. Removing a DPU withdraws its routes. The DPU's lifecycle can require
a restart; the switch does not. Do not detach the ToR's permanent NICs or run
`stack down` on the switch when changing the connected DPU inventory.

This topology requires the runtime with 33-slot support and rebuilt parent and
fabric images. Existing smaller ToRs require one recreation; existing mlx5
VMs retain their NIC capacity and explicit PCI addresses.

Each host's /31 peers with its DPU. Two independent uplinks per DPU peer with the
[stock-FRR ToR](../../library/network/tor/README.md) using unnumbered BGP/EVPN.
NICo assigns tenant networks and VTEPs. The ToR terminates discovered L3VNIs
only to provide routed access to the shared control-plane services.
The fabric image provides IPv4 NAT for cluster traffic routed into its DPU and
control-plane links. On each boot it discovers the management default-route
interface, enables forwarding, and atomically installs masquerading in its own
`nico_cluster_nat` nftables table before declaring readiness. It preserves other
firewall tables and does not restrict NAT to one tenant allocation. FRR announces
the existing IPv4 default route to the DPU peers; the MetalLB peer's export filter
continues to deny all routes. IPv6 is not masqueraded.
Cluster nodes must route egress through the ToR, and the ToR must have return
routes to their source addresses. This does not change nodes that already use
their own management egress.
The ToR also always connects to `nico-local-dpf-fabric`, the control plane's
`nico-vm-fabric` segment. This separate 1500-byte service-facing uplink has MAC
`52:54:00:30:00:fe`; boot discovers it by MAC and names it `cp-uplink`. Missing
this link fails fabric readiness. DPU links retain their order and 9216-byte MTU.
The intended service path is tenant host → DPU tenant VRF → VXLAN over the
fabric → ToR → control-plane fabric interface → DNS/PXE services.
`prepare.sh` and `configure-tenant.sh` run `configure-service-uplink.py` to persist
transit addresses and the CP return routes in systemd-networkd drop-ins: one for
the tenant prefix, and one `/32` through the ToR for each host admin address in
the stack's `NICO_LOCAL_HOST_LEASES`. Hosts sit behind their DPUs, not on the
control plane's directly attached admin network. `prepare.sh` installs these
routes right after `stack up`, so they exist before NICo first network-boots a
host. The
transit defaults to `10.125.0.0/30` (ToR `.1`, CP `.2`), overridable through
`NICO_LOCAL_PROVISIONING_TRANSIT_CIDR`; it must not overlap the site or lab
networks. The return route uses the same `NICO_LOCAL_TENANT_IP_PREFIX` and
`NICO_LOCAL_VPC_PREFIX_LENGTH` as tenant allocation (default `10.123.0.0/29`).
Keep these settings consistent across preparation and allocation. Changing an
installed routing drop-in fails with a migration hint, preserving retained routes.
The drop-ins survive reboot and regeneration of the CP base network file.

After transit setup, `prepare.sh` and `configure-tenant.sh` configure and verify
MetalLB BGP peering: the control-plane speaker uses ASN 64512 and the ToR uses
ASN 65000. `configure-service-bgp.py` reads the two live MetalLB pools and selects
the single control-plane node. The fabric image installs the FRR configuration
helper; rebuilding the generic ToR parent is unnecessary. The resulting managed
block persists in `/etc/frr/frr.conf`, survives fabric boot configuration, and
applies the additional FRR configuration without restarting DPU sessions.
Changing its peer or pool filter requires a planned migration; rerunning identical configuration is safe.

MetalLB retains L2 advertisements and additionally advertises individual service
`/32` routes over the transit. The ToR accepts only host routes within
`vip-pool-internal` and `vip-pool-external`, and exports no routes to MetalLB.
The ToR does not join Kubernetes. These are service VIP routes, not pod CIDRs.
Check the session and installed routes with:

```sh
python3 examples/nico-local/verify-service-bgp.py
```

For an isolated MicroK8s/MetalLB and actual fabric-image acceptance run:

```sh
vm image build -t nico-local-dpf/fabric:latest examples/nico-local/fabric/build
python3 examples/nico-local/tests/service-bgp/run.py
```

This requires the native `library/nico-deps` image and downloads the MetalLB
addon and a small HTTP workload. It removes its test stack on success or failure.
Local configuration regressions run with `bash examples/nico-local/tests/cp-uplink/test.sh`.
NAT regressions run with `python3 examples/nico-local/tests/fabric-nat/test.py`;
the fabric-routing acceptance workflow also checks both peers' NAT egress.

The DPF example restores PXE's `LoadBalancer` services with
`externalTrafficPolicy: Local` and removes the direct admin Multus attachments
from PXE and API, so host replies follow the routed return path. OOB attachments
remain available for provisioning, and API retains its fabric attachment. The generic
NICo lab's direct-bridge setup is unchanged.

The ToR image runs `nico-local-evpn-gateway.timer` every five seconds. Its
reconciler reads FRR's remote type-5 EVPN routes and creates a Linux VRF,
bridge, and VXLAN device for each advertised admin or tenant L3VNI. No VNI is
embedded in the image. FRR manages learned prefixes, VTEPs, router MACs and
FDB entries. Service VIPs are selectively imported from the default VRF and
advertised with each VNI's own route target. This keeps PXE and DNS traffic
on the provisioning VNI when another host enters a tenant network. The ToR
requires a VNI-specific target for both admin and tenant routes. It retains
withdrawn contexts for 60 seconds and preserves configuration if discovery fails.
The lab rejects overlapping prefixes across VNIs because its shared service
return path has no tenant-specific NAT or session mapping.

After DPF services become healthy, `run.sh` runs `configure-admin-gateway.py`.
It requires HBN's admin VRF to route exactly the stack's host leases, and starts
the ToR's EVPN gateway reconcile instead of waiting for its timer. It installs
nothing. The ToR needs no Kubernetes credentials and no workflow-driven FRR
restart.
Service VIPs use `192.168.51.0/24`, separate from the hosts' admin subnet
`192.168.49.0/24` and OOB subnet `192.168.50.0/24`. Hosts route service traffic
through their admin gateway; no proxy ARP is needed. The service address suffixes
are retained (PXE `.201`, recursive DNS `.206`, API `.221`).

`run.sh` then gates on `verify-admin-routes.py`, as does `configure-tenant.sh`
before Scout discovery and allocation. The gate verifies installed PXE, DNS, and API service
routes in every HBN admin VRF, the ToR's host return routes, and the control
plane's host return routes. It also fetches part of the real iPXE image over
the ToR's provisioning transit and requires stable checks before continuing.
Failures report the missing route and stop allocation. This is routing and
service readiness, not a host-facing DOCA dataplane probe.

This covers both admin and tenant return forwarding. The image does not bake
in allocated VNIs, tenant route targets, or host prefixes.
Tenant DNS/PXE access and LL registration are not established by link readiness.

Rebuild the fabric image before deploying this topology. Existing VMs are not
modified by editing or rendering these files. Retained eight-host stacks remain
readable by the workflow helpers, but cannot be rendered as fresh deployments
with this topology; migration requires a separately planned topology change.

Its fabric-port network configuration precedes the generic runtime DHCP rule,
and the ToR parent preserves FRR's routes and next hops when networkd restarts.

Modeled uplink CNI MTU is requested MTU + 50 for IPv4 VXLAN; tenant MTU is
unchanged. HBN uplink and host PF/VF representors use hardware MTU 9216,
including when CNI initially requests 1500 and HBN later raises its endpoint.
Host wires use 9000. The DPU GRO timer manages native endpoint offloads. Validate the actual DHCP-advertised MTU:
the automated tenant verifier's 1500-byte pings do not prove jumbo/SSH success.
Tenant allocation and traffic checks use hosts 1 and 2; additional hosts are
enrolled and DPF-verified but left unallocated. Third-host isolation is not tested.

Firmware inventory is synthetic. This does not model PCIe/DMA, physical
sanitization, DPDK/DOCA offload performance, routed ACL/security-group
enforcement, or tenant in-band API access through the ToR. VRF isolation is
not proof of ACL enforcement.

## Debug and focused tests

NICo-local disables mlx5 profiling and device tracing by default, including in
the rendered Spark topology. To enable diagnostics, set device
`parameters.log_level: debug` for management and firmware command logs, or
`error` for rejected commands and faults. Logs are written on the VM host under
`/tmp/mlx5-trace/<process-id>/`; set `parameters.log_level: off` to disable them.
Set `parameters.profiling: "true"` to enable profiling. Each VM's runtime log
then reports its loopback pprof URL; use `vm ps --format json` to find
`runtime.log_path`. CPU profiles and Go execution traces are captured on demand,
not continuously. See [mlx5 profiling](../../devices/mlx5/README.md#profiling)
for capture commands. Logging and profiling add overhead; keep
`parameters.log_level: off` and `parameters.profiling: "false"` for timing
comparisons. Applying changed parameters restarts attached VMs.

| Endpoint on the VM host | Service |
|---|---|
| `https://nico-api.nico-local.test:18443/admin/` | NICo UI |
| `http://127.0.0.1:18388/` | REST API |
| `http://127.0.0.1:18082/` | Keycloak |
| `http://127.0.0.1:18088/` | Temporal UI |

Resolve `nico-api.nico-local.test` to `127.0.0.1`. DPU console/SSH login:
`vm` / `nico-local`, passwordless sudo, direct root login disabled.
Use `vm machine console nico-local-dpf-dpu-1`.

The [live PCI check](tests/native-pci/live-test.sh) expects exactly one
`15b3:a2dc` pair in the guest. Functions 0 and 1 must both use `mlx5_core`.
Omit `--expected-slot` to detect either layout, or specify `03:00` for NICo
and `01:00` for the MST fixture. The [live switchdev check](tests/native-switchdev/live-test.sh)
uses the detected slot for both uplinks. From the source workspace, run
these checks against a running NICo DPU.

```sh
bash examples/nico-local/tests/native-pci/live-test.sh --expected-slot 03:00 nico-local-dpf-dpu-1
bash examples/nico-local/tests/native-switchdev/live-test.sh nico-local-dpf-dpu-1
```

The [native DOCA checks](tests/native-doca/) have narrower acceptance
criteria than the full lab.

The [fabric routing regression](tests/fabric-routing/README.md) uses two FRR
peers to verify learned kernel routes and bidirectional traffic across networkd
reconfiguration and restart, without restarting FRR or deploying NICo.


The control-plane bootstrap supplies factory and site-wide credentials for
discovery. NICo may rotate BMC passwords during enrollment. The host BMC persists
account changes in `/var/lib/vm-bmc-mock/accounts.json` across container and VM
restarts. Host inventory checks use the lab defaults.
Set `NICO_LOCAL_BMC_USERNAME` and `NICO_LOCAL_BMC_PASSWORD` to the current
credentials when needed. Session creation validates those credentials; a
successful GET alone does not establish authentication in the standalone mock.
Rebuilding an image does not reset accounts in existing BMC VMs or NICo's
credential records.

This disposable lab contains known credentials and signing material.
Do not expose it to untrusted networks or publish its images to an untrusted registry.

### DPU GRO

The DPU image enables `nico-local-disable-gro.timer` at boot. It disables
Generic Receive Offload (GRO) on non-loopback interfaces in the DPU and its
pod network namespaces, including HBN endpoints and representors. Each pass
rediscovers namespaces and interfaces, so pod recreation is covered within
15 seconds after the preceding pass completes. The control-plane and host
images are unchanged. This is a software data-path accommodation, not a
BlueField performance setting.

Inspect failures with `journalctl -u nico-local-disable-gro.service` inside
the DPU. A failed pass is reported; the timer retries with fresh discovery.
Run the local regression tests with:

```bash
python3 examples/nico-local/tests/disable-gro/test.py
```

## Tested Spark native DOCA profile

The three-host profile from the October 3 bandwidth test uses the unified mlx5
device directly on both fabric links, vendor DOCA OVS and the unchanged stock
OVS CNI. Both the DPU OS and NICo agent use checksum-pinned vendor MFT
4.34.1 Flint for firmware inventory; the device supplies its software release
and persistent factory MAC through firmware registers. It retains the virtio bootstrap/OOB links. It uses 1 vCPU/8 GiB per host,
8 vCPUs/16 GiB per DPU and 16 vCPUs/32 GiB for the control plane.

On Spark, export the stock CNI, then use the normal build and provisioning flow:

```sh
output=$(mktemp -d /tmp/nico-stock-cni.XXXXXXXX)
bash library/nico/lab/build/cni-image/export-stock.sh "$output"
export NICO_LOCAL_OVS_CNI_ARTIFACTS="$output"
export NICO_LOCAL_PROFILE=spark
export NICO_LOCAL_HOST_COUNT=3
bash examples/nico-local/run.sh
```

This uses normal image caching and provisions a fresh native lab. The renderer is also available for inspection with
`python3 examples/nico-local/render-spark.py`; run it on Spark when using
its generated firmware paths. No stack schema fields are added by the profile.

The profile selects [DOCA flavor v1](flavors/doca-on-v1.yaml) during image
construction. Stock HBN and native OVS use MTU 9100 on transports so
DOCA's extra 50 bytes fit the modeled 9216 limit. Native SF interfaces are
excluded from the base image's broad DHCP match. The control-plane transit
and service BGP setup remain part of the normal tenant workflow.

Measured host 1 → host 2: **1.331 Gbit/s**; reverse: **1.225 Gbit/s**.
Each run used one TCP stream for 30 seconds after a 3-second warmup, default
MSS, and had zero retransmits. Both hosts used `mlx5_core` on `ens19np0`.
Unfragmented 1500- and 9000-byte IP packets passed in both directions.

The live test required acknowledgement of completed DPU reboots and one NICo
DPU-agent restart after it fell back to embedded FMDS before external FMDS
started. These NICo lifecycle issues are not fixed by this profile. Host 2's
REST instance status was still Provisioning at test completion, despite a
working tenant network. The locally updated build workflow has regression
coverage but has not yet undergone a fresh full image build and deployment.
