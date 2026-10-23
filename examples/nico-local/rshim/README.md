<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
SPDX-License-Identifier: Apache-2.0
-->

# NICo with a stock BFB

Set `NICO_LOCAL_BFB_MODE=stock-rshim` to replace the repository-built DPU OS
bundle with the checksum-pinned [NVIDIA BFB](../../rshim/stock-bfb.json).
The default `repository` mode retains the existing workflow. This profile
requires native ARM64 KVM, the merged core RShim implementation, and the
startup/recovery fixes in [vmctl PR #284](https://github.com/NVIDIA-dev/vmctl/pull/284).
The direct core dependency pins that fix for validation.

NICo retains its Redfish provisioning and zero-trust DPU ownership. Each
virtual DPU BMC receives the RShim host function; its paired DPU receives the
chip connection and a private tmfifo network. On DPF's Redfish SimpleUpdate,
the BMC verifies the selected BFB's SHA256 and passes the original BFB and
DPF-generated `bf.cfg` to NVIDIA's `bfb-install`. It marks the Redfish task
complete only after the installed OS reports `DPU is ready`. Cancellation,
checksum failures and interrupted BMC jobs fail the task.
The BMC keeps its task journal inside the guest; vmctl's existing database
continues to own the boot media and its association with the target VM.

The vendor BFB is stored unchanged in the existing NICo artifact service. The
separate DPUFlavor supplies virtio disk support and virtual-board configuration,
preserving NICo's native DOCA OVS, HBN and stock OVS CNI selection. Physical
firmware flashing is disabled. Firmware-inventory checks still describe the
modeled BMC contract; they do not prove that a physical firmware image ran.

From the repository root, enter the composed workspace and follow the normal
NICo workflow:

```sh
git submodule update --init --recursive
./source-workspace bash
bash library/nico/lab/build/cni-image/export-stock.sh /absolute/path/cni-artifacts
export NICO_LOCAL_OVS_CNI_ARTIFACTS=/absolute/path/cni-artifacts
export NICO_LOCAL_BFB_MODE=stock-rshim
bash examples/nico-local/test.sh
```

The three-host stack uses 16 GiB per DPU in this mode. Generated image contexts
live under `examples/nico-local/output/`; source and public-key inputs are
staged before image construction. The managed public key and vsock SSH bridge
keep `vm shell` available after the BFB replaces the disk. No private key is
embedded in the DPU flavor.
Before enrollment, preparation briefly stops each host while removing its
DPU's initial configuration drive, so a host reset cannot restart the DPU
during that operation. The installed BFB then owns the DPF cloud-init seed.

`test.sh` includes `rshim/verify.sh`, which checks each BMC's installation result
and BFB digest, then verifies the installed Ubuntu version, 64 KiB page size,
virtio root disk and recovery services. It logs in through each BMC's RShim
console, waits for cloud-init, and checks the boot ID against the paired DPU.
The existing DPF, tenant, power-control and restart checks remain required.
Native ARM64 validation has passed the image builds, stock-BFB artifact
publication, DPF's BFB Ready check, and runtime control-plane startup. Full
qualification initially stopped on core vmctl namespace startup and failed-launch
recovery errors. PR #284 fixes those paths; recovery and removal of the retained
stack passed, and a clean NICo rerun is in progress. Redfish installation, serial
login, native HBN, tenant traffic and restart recovery have not yet passed this
profile's live test. Local tests do not establish HBN dataplane compatibility.

For recovery, enter `vm shell nico-local-dpf-dpu-bmc-1`, then run
`sudo screen /dev/rshim0/console` (install `screen` if needed). The public lab
login is `rshimdebug` / `rshim-disposable-test`, with sudo access. Detach with
Ctrl-A, D. DPU SSH and networking are not required. Close other serial readers
before attaching. Substitute BMC 2 or 3 to reach the other DPUs.

Collect the normal NICo diagnostics and remove the stack when finished:

```sh
bash examples/nico-local/down.sh
```
