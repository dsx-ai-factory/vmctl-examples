#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
# Keep the trust anchor stable: the DPU flavor embeds this public certificate.
set -euo pipefail
tls=${1:?usage: registry-certificate.sh TLS_DIRECTORY}
umask 077
install -d -m 0700 "$tls"
if [[ -e $tls/server.crt || -e $tls/server.key ]]; then
    [[ -f $tls/server.crt && -f $tls/server.key ]] || {
        echo 'Registry TLS certificate/key pair is incomplete; restore it or recreate the disposable lab.' >&2
        exit 1
    }
else
    stage=$(mktemp -d "$tls/.new.XXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    openssl req -x509 -newkey rsa:3072 -nodes -days 365 \
        -subj /CN=rshim-disposable-registry \
        -addext 'subjectAltName=IP:192.168.50.10' \
        -addext 'basicConstraints=critical,CA:TRUE' \
        -keyout "$stage/server.key" -out "$stage/server.crt"
    mv -- "$stage/server.key" "$tls/server.key"
    mv -- "$stage/server.crt" "$tls/server.crt"
fi
if ! openssl x509 -in "$tls/server.crt" -noout -checkend 86400; then
    echo 'Registry TLS certificate expires within 24 hours; recreate the disposable lab and its DPU flavor before provisioning. Existing trust was not rotated.' >&2
    exit 1
fi
openssl x509 -in "$tls/server.crt" -noout -checkip 192.168.50.10
openssl verify -CAfile "$tls/server.crt" "$tls/server.crt"
cert_key=$(openssl x509 -in "$tls/server.crt" -pubkey -noout | openssl pkey -pubin -outform DER | sha256sum)
private_key=$(openssl pkey -in "$tls/server.key" -pubout -outform DER | sha256sum)
[[ $cert_key == "$private_key" ]] || {
    echo 'Registry TLS certificate and key do not match; restore the pair or recreate the disposable lab.' >&2
    exit 1
}
