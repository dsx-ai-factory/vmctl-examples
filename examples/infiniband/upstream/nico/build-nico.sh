#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
nico_root=/opt/upstream/nico
records=$nico_root/build-records
install -d -m 0755 "$records" "$nico_root/bin"
export PATH=/opt/nico-rust/bin:$PATH
export CARGO_TARGET_DIR=/var/tmp/nico-target
export CARGO_HOME=/var/tmp/nico-cargo
export CARGO_PROFILE_DEV_DEBUG=0
export CARGO_PROFILE_DEV_INCREMENTAL=false
export CARGO_BUILD_JOBS=${NICO_BUILD_JOBS:-4}

record() {
    local label=$1
    shift
    local result
    set +e
    timeout --signal=TERM --kill-after=30s "${NICO_BUILD_TIMEOUT:-3600}s" "$@" > "$records/$label.log" 2>&1
    result=$?
    set -e
    printf '%s\n' "$result" > "$records/$label.exit"
    cat "$records/$label.log"
    return "$result"
}

cd "$nico_root/source"
sha256sum -c "$nico_root/nico-source-files.sha256" > "$records/source-before.log"
rustc --version --verbose > "$records/rustc.txt"
cargo --version > "$records/cargo.txt"
record library-build cargo build --locked -p carbide-host-support --lib
# Link an external caller against the library artifact. No example, test,
# manifest or lockfile is inserted into the pinned upstream source tree.
native_flags=()
for nico_native in "$CARGO_TARGET_DIR"/debug/build/*/out; do
    [[ ! -d $nico_native ]] || native_flags+=( -L "native=$nico_native" )
done
record caller-build rustc --edition=2024 --crate-name nico_ib_discovery \
    "$nico_root/discovery.rs" --extern "carbide_host_support=$CARGO_TARGET_DIR/debug/libcarbide_host_support.rlib" \
    -L "dependency=$CARGO_TARGET_DIR/debug/deps" "${native_flags[@]}" \
    -o "$nico_root/bin/ib-discovery"
record classifier-ib cargo test --locked -p carbide-host-support --lib \
    hardware_enumeration::tests::mlnx_ib_capable_cases -- --exact --nocapture
record classifier-dpu cargo test --locked -p carbide-host-support --lib \
    hardware_enumeration::tests::is_dpu_cases -- --exact --nocapture
python3 - <<'PY'
from pathlib import Path
for label in ('classifier-ib', 'classifier-dpu'):
    text = (Path('/opt/upstream/nico/build-records') / (label + '.log')).read_text()
    if 'test result: ok. 1 passed; 0 failed; 0 ignored;' not in text:
        raise SystemExit('Pristine classifier did not run exactly once: ' + label)
PY
sha256sum -c "$nico_root/nico-source-files.sha256" > "$records/source-after.log"
sha256sum "$nico_root/bin/ib-discovery" "$nico_root/discovery.rs" "$nico_root/check-discovery.py" \
    "$nico_root/source/Cargo.lock" > "$records/artifacts.sha256"
