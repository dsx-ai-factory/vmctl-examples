#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Generate deployment inputs; keep all upstream test sources unchanged."""
import base64
import importlib.util
import json
import pathlib
import sys

import yaml

source = pathlib.Path(sys.argv[1])
output = pathlib.Path('/var/lib/dpf/rshim-profile')
output.mkdir(mode=0o700, parents=True, exist_ok=True)
namespace = 'dpf-operator-system'


def manifest(api, kind, name, spec, namespaced=True):
    metadata = {'name': name}
    if namespaced:
        metadata['namespace'] = namespace
    return {'apiVersion': api, 'kind': kind, 'metadata': metadata, 'spec': spec}


def write(name, value):
    path = output / name
    path.write_text(yaml.safe_dump(value, sort_keys=False))
    return str(path)


pv = manifest('v1', 'PersistentVolume', 'dpf-stock-bfb', {
    'capacity': {'storage': '20Gi'}, 'volumeMode': 'Filesystem',
    'accessModes': ['ReadWriteOnce'], 'persistentVolumeReclaimPolicy': 'Retain',
    'storageClassName': '',
    'hostPath': {'path': '/var/lib/dpf/bfb', 'type': 'DirectoryOrCreate'},
    'nodeAffinity': {'required': {'nodeSelectorTerms': [{'matchExpressions': [
        {'key': 'kubernetes.io/hostname', 'operator': 'In', 'values': ['management']}
    ]}]}},
}, namespaced=False)
pvc = manifest('v1', 'PersistentVolumeClaim', 'bfb-pvc', {
    'volumeName': 'dpf-stock-bfb', 'storageClassName': '',
    'accessModes': ['ReadWriteOnce'], 'resources': {'requests': {'storage': '20Gi'}},
})
operator = manifest('operator.dpu.nvidia.com/v1alpha1', 'DPFOperatorConfig', 'dpfoperatorconfig', {
    'overrides': {'kubernetesAPIServerVIP': '192.168.50.10', 'kubernetesAPIServerPort': 6443,
                  'flannelSkipCNIConfigInstallation': False},
    'networking': {'controlPlaneMTU': 1500, 'highSpeedMTU': 9000},
    'monitoring': {'disable': False, 'openTelemetryCollector': {
        'logging': {'endpoint': 'http://192.168.50.10:30050'},
    }},
    'nodeSRIOVDevicePluginController': {'disable': False},
    'kamajiClusterManager': {'disable': True},
    'staticClusterManager': {'disable': False},
    'flannel': {'podCIDR': '10.244.0.0/16'},
    'provisioningController': {'bfbPVCName': 'bfb-pvc', 'installInterface': {'installViaHostAgent': {}}},
})
baseline = sys.argv[2] if len(sys.argv) > 2 else 'v26.4.0'
write('registry-probe.yaml', manifest('svc.dpu.nvidia.com/v1alpha1', 'DPUServiceTemplate',
    'rshim-registry-probe', {
        'deploymentServiceName': 'rshim-registry-probe',
        'helmChart': {'source': {
            'repoURL': 'oci://192.168.50.10:5000/rshim-tests',
            'chart': 'dummydpuservice-chart',
            # install-registry publishes the current test chart for both baselines.
            'version': 'v26.4.0',
        }},
    }))
prerequisites = [pv, pvc, operator]
cluster = manifest('provisioning.dpu.nvidia.com/v1alpha1', 'DPUCluster', 'dpu-cluster-1', {
    'type': 'static', 'maxNodes': 2, 'kubeconfig': 'dpu-cluster-1-admin-kubeconfig',
})
pin = json.loads(pathlib.Path('/tmp/stock-bfb.json').read_text())
bfb = manifest('provisioning.dpu.nvidia.com/v1alpha1', 'BFB', 'bf-bundle', {'url': pin['url']})
flavor = yaml.safe_load(pathlib.Path('/tmp/rshim-flavor.yaml').read_text())
flavor['spec']['configFiles'].append({
    'operation': 'override', 'path': '/usr/local/libexec/rshim-cloud-config',
    'permissions': '0644', 'raw': pathlib.Path('/tmp/rshim-cloud-config.py').read_text(),
})
module_spec = importlib.util.spec_from_file_location('platform_config', '/tmp/rshim-platform-config.py')
platform_config = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(platform_config)
platform_config.prepare_operator(operator, baseline)
operator['spec']['flannel']['helmChart'] = (
    'oci://192.168.50.10:5000/rshim-tests/dpu-networking:' + baseline)
operator['spec']['multus'] = {'helmChart': operator['spec']['flannel']['helmChart']}
platform_config.prepare_flavor(flavor, pathlib.Path('/tmp/rshim-native-network.sh').read_text(),
                              pathlib.Path('/tmp/rshim-kubelet-network.sh').read_text(),
                              pathlib.Path('/tmp/rshim-guest-log.py').read_text(),
                              pathlib.Path('/tmp/rshim-ovs-cni.py').read_text(),
                              baseline=baseline,
                              multus_config=(output / f'multus-{baseline}.conf').read_text())
certificate = pathlib.Path('/usr/local/share/ca-certificates/rshim-registry.crt').read_bytes()
encoded = base64.b64encode(certificate).decode()
flavor['spec']['bfcfgParameters'].append('''rshim_install_registry_ca() {
  mkdir -p /mnt/usr/local/share/ca-certificates || return
  printf '%s' ''' + encoded + ''' | base64 -d >/mnt/usr/local/share/ca-certificates/rshim-registry.crt || return
  chroot /mnt update-ca-certificates
}''')
write('flavor.yaml', flavor)
config_dir = source / 'test/e2e'
config = yaml.safe_load((config_dir / 'config-provisioning-physical.yaml').read_text())
for key, value in config.items():
    if isinstance(value, str):
        config[key] = str((config_dir / value).resolve())
    elif isinstance(value, list):
        config[key] = [str((config_dir / path).resolve()) for path in value]
config.update({
    'provisioningControllerPVC': write('pvc.yaml', pvc),
    'dpuClusters': [write('cluster.yaml', cluster)],
    'bfb': write('bfb.yaml', bfb),
    'dpuFlavor': str(output / 'flavor.yaml'),
    'numberOfDPUNodes': 2, 'numberOfDPUsPerNode': 1,
    'useExternalNodeReboot': True,
})
write('config.yaml', config)
(output / 'prerequisites.yaml').write_text(yaml.safe_dump_all(prerequisites, sort_keys=False))
