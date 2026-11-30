#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Full upstream test execution, restricted to an explicitly prepared isolated fleet.
set -euo pipefail
[[ $# == 4 ]] || { echo 'usage: run.sh ADAPTED_SOURCE KUBECONFIG CI_SETUP_INFO NEW_EVIDENCE' >&2; exit 2; }
# Upstream appends TAG itself; a tagged input produces an invalid double tag.
netutils_repository=${NETUTILS_IMAGE:-}
[[ ${netutils_repository##*/} != *:* && $netutils_repository != *@* ]] || { echo 'NETUTILS_IMAGE must be an untagged repository; TAG is appended by upstream.' >&2; exit 2; }
runner_dir=$(cd -- "$(dirname -- "$0")" && pwd)
source_tree=$(realpath "$1")
kubeconfig=$(realpath "$2")
setup_info=$(realpath "$3")
evidence=$(realpath -m "$4")
[[ ! -e $evidence ]] || { echo 'Evidence destination already exists' >&2; exit 2; }
for required in HELM_REGISTRY DOCKER_IO_REGISTRY TAG NETUTILS_IMAGE XPLANE_CHART_REPO XPLANE_CHART_VERSION VPC_REGISTRY VPC_TAG BFS_OS_ISO_URL BFS_NIC_FW_URL BFS_PLDM_FW_BUNDLE_URL_MT_0000001774 E2E_ZT_BMC_USERNAME E2E_ZT_BMC_PASSWORD PHYSICAL_PASSWORD; do
 [[ -n ${!required:-} ]] || { echo "Required environment variable is unset: $required" >&2; exit 2; }
done
python3 - "$source_tree" "$setup_info" <<'PY'
import hashlib,json,pathlib,sys,yaml
src=pathlib.Path(sys.argv[1]);meta=json.loads((src/'vmctl-domain0-hack.json').read_text())
assert meta['upstreamRevision']=='e79ad3078c9a9051ec41d3512d57c66ceab585ff'
assert meta['productionServicesModified'] is False
assert meta['rdmaMinimumAverageGbitPerSecond']==300.0
assert hashlib.sha256((src/meta['changedFile']).read_bytes()).hexdigest()==meta['patchedSHA256']
assert 'RDMAMinAvgBWGbit: 300.0' in (src/meta['changedFile']).read_text()
setup=yaml.safe_load(pathlib.Path(sys.argv[2]).read_text())
assert isinstance(setup,dict) and len(setup)==2,'two isolated BF4 nodes are required'
for serial,entry in setup.items():
 assert entry.get('host-bmc-ip') and entry.get('host-oob-ip'),f'{serial}: missing host mapping'
PY
# The marker must be created by this fixture's cluster bootstrap. Never set it
# on the existing NICo/BF3 fleet to bypass this check.
marker=$(kubectl --kubeconfig "$kubeconfig" -n kube-system get configmap vmctl-weave-physical-fixture -o 'jsonpath={.data.fixture}')
[[ -n ${WEAVE_FIXTURE_ID:-} && $marker == "$WEAVE_FIXTURE_ID" ]] || { echo 'Refusing cluster without the isolated-fleet ownership marker' >&2; exit 2; }
# Reuse only an explicitly owned, already Ready two-DPU fixture.
[[ ${WEAVE_REUSE_PROVISIONED:-} == 1 ]] || { echo 'Reuse mode must be explicit' >&2; exit 2; }
kubectl --kubeconfig "$kubeconfig" -n dpf-operator-system get dpus -o json |
 python3 -c 'import json,sys; x=json.load(sys.stdin)["items"]; assert len(x)==2 and all(d["status"]["phase"]=="Ready" for d in x), "two existing Ready DPUs required"'
python3 "$runner_dir/verify-prepared.py" "$source_tree"
mkdir "$evidence"
cp "$source_tree/vmctl-domain0-hack.json" "$evidence/source-adaptation.json"
kubectl --kubeconfig "$kubeconfig" -n dpf-operator-system get dpus,dpuclusters,dpudeployments -o json > "$evidence/reuse-before.json"
suite_status=0
(
 cd "$source_tree"
 if [[ -n ${WEAVE_TEST_BINARY:-} ]]; then
  [[ -x $WEAVE_TEST_BINARY ]] || { echo 'Prebuilt runner is not executable' >&2; exit 2; }
  python3 "$runner_dir/verify-prepared.py" "$source_tree" "$WEAVE_TEST_BINARY"
  cp "$WEAVE_TEST_BINARY" "$evidence/weave.test"
 else
  CGO_ENABLED=0 go test -c -o "$evidence/weave.test" ./test/e2e
 fi
 cd test/e2e
 export E2E_CI_SETUP_INFO_PATH="$setup_info"
 export DPF_E2E_COLLECT_RESOURCES=false
 export ARTIFACTS_DIR="$evidence/upstream-artifacts"
 "$evidence/weave.test" -ginkgo.v -ginkgo.no-color -ginkgo.timeout=3h \
  '-ginkgo.label-filter=WeavePhysical && ZeroTrust && !SDN && !DPFVPCOVN && !WeaveBF3' \
  -ginkgo.json-report="$evidence/ginkgo.json" -ginkgo.junit-report="$evidence/junit.xml" \
  -e2e.config=./config-provisioning-zt-physical-bf4-weave.yaml \
  -e2e.testKubeconfig="$kubeconfig" \
  -e2e.skip-cleanup.suite \
  -e2e.skip-cleanup.named-scopes=weave-physical-prerequisites
) >"$evidence/suite.log" 2>&1 || suite_status=$?
kubectl --kubeconfig "$kubeconfig" -n dpf-operator-system get dpus,dpuclusters,dpudeployments -o json > "$evidence/reuse-after.json"
python3 "$runner_dir/check-identities.py" "$evidence/reuse-before.json" "$evidence/reuse-after.json"
python3 - "$evidence" "$suite_status" <<'PY'
import json,pathlib,sys
out=pathlib.Path(sys.argv[1]);status=int(sys.argv[2])
if not (out/'ginkgo.json').exists():
 (out/'result.json').write_text(json.dumps({'fullWeavePhysicalSuitePassed':False,'suiteExitCode':status,'reportAvailable':False},indent=2)+'\n')
 raise SystemExit('Runner/build failed before a Ginkgo report was produced; inspect suite.log')
reports=json.loads((out/'ginkgo.json').read_text())
assert len(reports)==1
r=reports[0]
assert not r['SuiteConfig']['DryRun']
assert r['PreRunStats']=={'TotalSpecs':450,'SpecsThatWillRun':28}
specs=[s for s in r['SpecReports'] if s.get('LeafNodeType')=='It' and s.get('State')=='passed']
passed=status==0 and r['SuiteSucceeded'] and len(specs)==28
(out/'result.json').write_text(json.dumps({'adaptedPhysicalHarness':True,'dryRun':False,'suiteExitCode':status,'passedSpecs':len(specs),'rdmaMinimumAverageGbitPerSecond':300.0,'fullWeavePhysicalSuitePassed':passed},indent=2)+'\n')
if not passed:raise SystemExit('Full suite did not pass; inspect result.json and suite.log')
PY
