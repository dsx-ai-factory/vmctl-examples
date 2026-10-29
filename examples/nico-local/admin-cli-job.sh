#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Runs a nico-admin-cli script inside the control plane, as root in the NICo
# VM. The script runs in a Job from NICo's own image with a short-lived client
# certificate issued by NICo's Vault, and sees the CLI as $cli. Secret values
# from an optional KEY=VALUE file reach it as environment variables. The Job's
# output is printed; its resources are always removed.
#
#   admin-cli-job.sh NAME SCRIPT [SECRETS]
set -euo pipefail

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
  echo "usage: $0 NAME SCRIPT [SECRETS]" >&2
  exit 2
fi
name=$1
script=$2
secrets=${3:-}
case "$name" in
  *[!a-z0-9-]*|'') echo "job name must be lowercase letters, digits and dashes" >&2; exit 2 ;;
esac

kubectl() {
  /snap/bin/microk8s kubectl "$@"
}
namespace=nico-system
api_hostname=nico-api.nico-system.svc.cluster.local
registry=$(cat /usr/share/nico/image-registry)
tag=$(cat /usr/share/nico/image-tag)
job=nico-local-admin-$name
work_dir=$(mktemp -d /tmp/nico-local-admin-cli.XXXXXX)

cleanup() {
  status=$?
  trap - EXIT
  if ! error=$(kubectl delete job/"$job" secret/"$job-client" secret/"$job-values" \
      configmap/"$job-script" -n "$namespace" --ignore-not-found 2>&1); then
    printf 'warning: could not remove admin CLI job resources\n  job: %s\n  system error: %s\n' \
      "$job" "$error" >&2
  fi
  rm -rf -- "$work_dir"
  exit "$status"
}
trap cleanup EXIT

vault_token=$(kubectl -n vault get secret vaultroottoken -o jsonpath='{.data.token}' | base64 -d)
printf '%s\n' "$vault_token" |
  kubectl -n vault exec -i vault-0 -- sh -c \
    'read -r VAULT_TOKEN; export VAULT_TOKEN VAULT_SKIP_VERIFY=true
     vault write -format=json nicoca/issue/nico-cluster common_name="$1" ttl=1h' \
    _ "$api_hostname" >"$work_dir/certificate.json"
unset vault_token
jq -er '.data.certificate' "$work_dir/certificate.json" >"$work_dir/client.crt"
jq -er '.data.private_key' "$work_dir/certificate.json" >"$work_dir/client.key"
jq -er '.data.issuing_ca' "$work_dir/certificate.json" >"$work_dir/ca.crt"

kubectl delete job "$job" -n "$namespace" --ignore-not-found >/dev/null
kubectl create secret generic "$job-client" -n "$namespace" \
  --from-file=client.crt="$work_dir/client.crt" \
  --from-file=client.key="$work_dir/client.key" \
  --from-file=ca.crt="$work_dir/ca.crt" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
if [ -n "$secrets" ]; then
  kubectl create secret generic "$job-values" -n "$namespace" \
    --from-env-file="$secrets" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
else
  kubectl create secret generic "$job-values" -n "$namespace" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi
kubectl create configmap "$job-script" -n "$namespace" \
  --from-file=run.sh="$script" --dry-run=client -o yaml | kubectl apply -f - >/dev/null

lb_ip=$(kubectl get service nico-api-external -n "$namespace" \
  -o jsonpath='{.status.loadBalancer.ingress[0].ip}')
if [ -z "$lb_ip" ]; then
  echo "nico-api-external has no load-balancer address" >&2
  exit 1
fi

kubectl apply -f - >/dev/null <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: $job
  namespace: $namespace
spec:
  backoffLimit: 0
  activeDeadlineSeconds: 300
  template:
    spec:
      restartPolicy: Never
      hostAliases:
        - ip: "$lb_ip"
          hostnames: ["$api_hostname"]
      volumes:
        - name: client
          secret:
            secretName: $job-client
        - name: script
          configMap:
            name: $job-script
      containers:
        - name: admin-cli
          image: "$registry/nvmetal-carbide:$tag"
          command: ["/bin/sh", "-eu", "/script/run.sh"]
          env:
            - name: cli
              value: /opt/carbide/nico-admin-cli
            - name: API_URL
              value: "https://$api_hostname:443"
            - name: ROOT_CA_PATH
              value: /certs/ca.crt
            - name: CLIENT_CERT_PATH
              value: /certs/client.crt
            - name: CLIENT_KEY_PATH
              value: /certs/client.key
          envFrom:
            - secretRef:
                name: $job-values
          volumeMounts:
            - name: client
              mountPath: /certs
              readOnly: true
            - name: script
              mountPath: /script
              readOnly: true
EOF

# Wait for the Job to succeed or fail, whichever comes first.
outcome=
for _ in $(seq 150); do
  outcome=$(kubectl get job "$job" -n "$namespace" \
    -o jsonpath='{.status.succeeded}/{.status.failed}')
  case "$outcome" in
    1/*|*/1) break ;;
  esac
  sleep 2
done
kubectl logs job/"$job" -n "$namespace"
case "$outcome" in
  1/*) ;;
  */1)
    printf 'admin CLI job failed\n  job: %s\n' "$job" >&2
    exit 1
    ;;
  *)
    printf 'admin CLI job did not finish within 300s\n  job: %s\n' "$job" >&2
    exit 1
    ;;
esac
