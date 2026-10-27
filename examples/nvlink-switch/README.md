<!--
SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# NVLink switch lab

NICo with the Rack Management Service (RMS), and one NVLink switch tray. NICo
enrolls the tray; RMS installs its certificates and configures its scale-up
fabric; NICo's NVLink monitor then reaches the tray's NMX controller.

```
              admin 192.168.49.0/24
   host ── nico (NICo + RMS) ── fabric
                 │ 192.168.50.1
   switch management (NICo underlay) 192.168.50.0/24
        ┌────────┴─────────┐
   nvswitch-bmc        nvswitch
   192.168.50.10       192.168.50.11
   Redfish, power  ──▶ NVOS: NVUE, SSH, NMX-C
```

## Run

On a native arm64 host with KVM, with these library images built from
vmctl-library (`deps/vmctl-library`): `library/nico-images-arm64`,
`library/bmc-arm64` and `library/nvswitch-arm64`.

```sh
./examples/nvlink-switch/run.sh     # build, start, enroll, wait for Ready
./examples/nvlink-switch/verify.sh  # re-check NICo's view of the switch
./examples/nvlink-switch/down.sh    # remove the lab
```

`run.sh` builds the lab's two images (`prepare.sh`), starts the stack, enrolls
the switch (`enroll.sh`) and waits until NICo reports the switch Ready with
`CONTROL_PLANE_STATE_CONFIGURED` (`verify.sh`, up to an hour).

## Images

| Image | Built from | Adds |
| --- | --- | --- |
| `nvlink-switch/control-plane` | `library/nico-images-arm64` | NICo installed by its own `setup.sh` with RMS; the RMS API server built from pinned `nv-rms` source (`control-plane/build/rms/`) and installed with `nv-rms`'s chart |
| `nvlink-switch/switch-bmc` | `library/bmc-arm64` | A static address on the switch management network |
| `library/nvswitch-arm64` | (used as is) | Simulated NVOS |

The control-plane recipe is a copy of vmctl-library's NICo PXE control plane
with these changes:

- `setup.sh` installs RMS (`install-prerequisites.sh`, `provision.sh`).
- `prepare-core-values.py` enables the component manager (switches through
  RMS; compute trays and power shelves `mock`), RMS, and NICo's NVSwitch client
  certificate. It adds the site configuration below.
- `rms/configure-values.py` has RMS drive switches over mTLS. cert-manager
  issues, from NICo's Vault, the switch identity RMS installs
  (`nvswitch.nvlink-lab.test`) and RMS's client identity.
- `configure-runtime.sh` gives the control plane `NICO_OOB_ADDRESS` on the
  switch management network.

## NICo configuration

The site configuration adds:

- `[switch_state_controller] switch_mtls_services = ["nvue_api",
  "scale_up_fabric_manager"]`: RMS binds certificates to NVUE and NMX-C. The
  simulated tray has no gNMI or NMX-T telemetry endpoints.
- `[nvlink_config]`: enabled, over mTLS with NICo's NVSwitch client
  certificate, verifying the switch as `nvswitch.nvlink-lab.test`.
- `[rack_profiles.NVLINKLAB_NVIDIA_NO_POWERSHELF]`: one NVIDIA switch, no
  compute trays and no power shelves, topology
  `gb200_nvl72r1_c2g4_topology`. NICo derives the profile name from the rack
  group's topology (`nvlinklab`), its members' manufacturer and the absence of
  power shelves.
- `[rack_validation_config] enabled = false`.

## Enrollment

`enroll.sh` runs `nico-admin-cli` in the control plane (`nico-admin.sh`,
`admin-cli-job.sh`) with a short-lived certificate from NICo's Vault:

1. Site-wide BMC root and UEFI credentials, which site exploration requires,
   and the switch BMC's own credentials.
2. Expected rack group `nvlink-lab-group` (topology `nvlinklab`) with rack
   `nvlink-lab-rack`, then the expected rack.
3. The expected switch: BMC `02:72:01:00:00:10` at `192.168.50.10`, NVOS
   `02:72:01:00:00:11` at `192.168.50.11`, NVOS admin credentials, the rack, and
   retained BMC credentials (NICo keeps the BMC's factory password).

Both addresses are inside NICo's underlay segment, so NICo preallocates them
without DHCP.

## Reach NICo from the host

The lab publishes NICo on its own host ports, so it can run beside the NICo
lab: 28443 (UI and API), 28388 (REST), 28082 (Keycloak) and 28088 (Temporal).

## Use another nico-admin-cli command

```sh
cat >/tmp/show.sh <<'EOF'
"$cli" switch show
"$cli" rack show
EOF
./examples/nvlink-switch/nico-admin.sh show /tmp/show.sh
```

## Focused test

`tests/values` renders the lab's NICo and RMS values from upstream values
pinned under `tests/values/fixtures` (NICo `5bd234db`). It catches a NICo pin
bump that moves the text these scripts edit:

```sh
./examples/run-test.sh --test nvlink-switch/values
```

## Status

Qualified on an arm64 GB10 host (spark4, 2026-10-27): from no VMs, `run.sh`
with cached images reached the end state in about 10 minutes. `verify.sh`
confirmed:

- the switch Ready with fabric manager status `ok` /
  `CONTROL_PLANE_STATE_CONFIGURED`, as primary, at slot 19, tray 0 (from RMS);
- the rack Ready with one switch;
- the NVLink domain UUID the switch's NMX controller reports, recorded by
  NICo's NVLink monitor after Hello over mTLS.

On the switch, RMS installed its Vault-issued certificates. NVUE and NMX-C then
require client certificates.

Not covered: amd64 hosts, GPU compute trays and NVLink partitioning, more than
one switch tray, NVOS password rotation and firmware.
