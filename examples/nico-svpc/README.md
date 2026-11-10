# NICo S-VPC demo

This example creates two Spectrum-X partitions through NICo REST, lets Core
allocate their VNIs, and waits for Site inventory reconciliation. The separate
[software packet lab](PACKET-LAB.md) applies those allocations through stock
Weave and exercises CX9-backed forwarding, partition isolation, withdrawal and
service restart. That lab uses an explicit adapter; NICo machine onboarding and
the full instance/DPU-agent attachment workflow remain outstanding.

Here S-VPC means the tenant's Spectrum-X partition, using NICo's ASTRA/Weave
integration. NICo also has a separate legacy SVPC/MQTT card-management path;
that is not the intended backend for this example.

## Observed first stage, 2026-11-03

| Partition | Core/REST ID | Allocated VNI | REST state |
| --- | --- | --- | --- |
| cx9-svpc-demo-a | b8eb729a-544a-4707-a43c-f5115f521837 | 12006 | Ready |
| cx9-svpc-demo-b | 742341bd-d6df-4ad8-a089-7e4b449e8b71 | 12007 | Ready |

Site: `988b948c-7d4f-4094-a4bd-f618f389694a` (`nico-local-dns-lab`).
Controller VM: `nico-local-dpf-nico`, resumed from its preserved disk.
The initial creation failed with HTTP 429 because Core's `dpa-vni` pool was
empty. The stock admin CLI added the half-open range `[12000,12031)`, giving
31 available values. Retrying created both partitions without specifying VNIs.
The controller independently selected the values shown above.

Core's stock `nico-admin-cli spx-partition show` agreed with REST on the two
IDs and VNIs. `dpa show` returned an empty interface list. A successful partition
allocation is therefore **not evidence of NIC configuration or traffic isolation**.
The existing CX9 Xplane and BF3 Weave packet tests remain separate evidence.

## Repeat the partition stage

Run on spark4 with the installed `vm` CLI. The example assumes the preserved
NICo-local deployment and its normal disposable-lab authentication setup.
`pool-job.yaml` pins the existing lab's Core image by OCI index digest, not by
Kubernetes' container configuration digest. It is not a portable public image.

If the DPA VNI pool is absent, copy `bootstrap-pool-auth.sh` and `pool-job.yaml`
into the controller VM. Run the bootstrap script there as root, then apply the
Job with `sudo /snap/bin/microk8s kubectl apply -f /tmp/pool-job.yaml`. The script
uses the disposable lab's existing Vault issuer to obtain a one-hour client
certificate; it prints no keys or tokens and removes temporary files. The Job
mounts that certificate and calls the normal resource-pool API. Do not use this
bootstrap on a production site. A finished Job must be removed explicitly before
rerunning it; adding pool capacity does not shrink existing pools.

From a checkout containing this example and the NICo-local example:

```bash
cd examples/nico-svpc
NICO_LOCAL_KEYCLOAK_ORIGIN=http://127.0.0.1:28082 \
  bash ../nico-local/get-token.sh |
  python3 partitions.py create \
    --api http://127.0.0.1:28388/v2/org/ncx/nico \
    --site 988b948c-7d4f-4094-a4bd-f618f389694a \
    --evidence /home/dt-admin/nico-svpc-demo/evidence
```

Use `inspect` instead of `create` for read-only checking. The token is read from
stdin and never saved. Existing matching demo-owned objects are reused; objects
with the same name but a different ownership label are rejected. Successful
creates are recorded immediately. If a request times out, inspect actual state
before retrying: a timeout does not prove that Core rejected the mutation.

Allow the Site inventory cycle to converge; the script defaults to a ten-minute
wait and does not force Ready states or write the database. It requires two
separate nonzero 24-bit VNIs and persists responses to the evidence directory.
After bootstrap, remove the demo Jobs and `secret/cx9-svpc-demo-admin`; retain
partition records and evidence for the next stage. The pool range stays allocated
to this lab. No teardown script deletes tenant resources implicitly.

## Future full NICo integration

1. Onboard two modeled hosts and their managed NIC/DPU endpoints into NICo.
   Existing standalone `astra-*` and `cx9-planeprobe-*` VMs are not yet those
   NICo-managed machines. Do not attach their MACs to unrelated machine records.
2. Enable the ASTRA site configuration and report actual device inventory.
   Use stock NICo DPU agents and stock Weave; preserve a trace from the NICo
   partition/instance intent to the Weave network and attachment revision.
3. Put the endpoints in partition A and verify a stock RDMA WRITE with the
   host-RAM mock-GPU shortcut. Capture the overlay VNI and compare received bytes.
4. Move one endpoint to partition B through NICo. Keep addresses and the physical
   path usable, and prove cross-partition traffic is blocked.
5. Return both endpoints to A; require successful transfers again. Delete an
   attachment through NICo and prove forwarding is withdrawn.
6. Extend to two endpoint pairs with overlapping tenant addresses, and check
   isolation and service restart reconciliation. A positive transfer on each
   side is necessary before accepting a negative isolation result.

## Papercuts and evidence

- Resuming the old controller required waiting for MicroK8s, Postgres, Temporal,
  authentication and the Site agents. Early connection failures were startup
  transients; the services subsequently recovered.
- REST HTTP 429 represented **pool exhaustion**, not a request-rate limit.
- The ordinary API server's SPIFFE identity cannot administer pools. The lab's
  bootstrap admin identity is temporary and had already been cleaned up; the
  example issues a fresh short-lived certificate through the same lab issuer.
- Kubernetes `imageID` identified a container config blob. Using it as the OCI
  manifest reference failed; containerd's OCI index digest resolved the image.
- Pool `end` is exclusive: 12000–12031 adds 31 values, through 12030.
- REST ownership labels survived, but the deployed Core inventory returned
  empty metadata labels. Do not assume label propagation across this version pair.
- Ready means partition inventory has reconciled. It says nothing about a host
  attachment; NICo currently has no ASTRA interfaces in this lab.

Remote evidence: `/home/dt-admin/nico-svpc-demo/evidence` on spark4.
Local evidence: `/home/awrenn/tmp/nico-svpc-demo`.
Long-running logs: `/home/awrenn/.local/state/codex-tmux/nico-svpc-*.log`.
No GPU passthrough, BF4 firmware, DPA execution or hardware multipath qualification
was added. Real RTX Pro GPU memory and TLA+ validation for any future out-of-order
recovery changes remain on the [project TODO](../../deps/vmctl-library/docs/spectrum-x-todo.md).
