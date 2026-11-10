#!/bin/bash
set -euo pipefail
k() { /snap/bin/microk8s kubectl "$@"; }
work=$(mktemp -d /tmp/cx9-svpc-cert.XXXXXX)
chmod 700 "$work"
trap 'rm -rf -- "$work"' EXIT
# Use the disposable lab's normal Vault certificate issuer. No key or token
# is returned to the invoking terminal.
k -n vault get secret vaultroottoken -o jsonpath='{.data.token}' | base64 -d |
 k -n vault exec -i vault-0 -- sh -c 'VAULT_TOKEN=$(cat); export VAULT_TOKEN VAULT_SKIP_VERIFY=true; vault write -format=json nicoca/issue/nico-cluster common_name=carbide-api.forge ttl=1h' > "$work/issued.json"
jq -er '.data.certificate' "$work/issued.json" > "$work/client.crt"
jq -er '.data.private_key' "$work/issued.json" > "$work/client.key"
jq -er '.data.issuing_ca' "$work/issued.json" > "$work/ca.crt"
k create secret generic cx9-svpc-demo-admin -n nico-system --from-file=client.crt="$work/client.crt" --from-file=client.key="$work/client.key" --from-file=ca.crt="$work/ca.crt" --dry-run=client -o yaml | k apply -f - >/dev/null
