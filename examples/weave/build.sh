#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -euo pipefail
[[ $# == 2 ]] || { echo 'usage: build.sh PREPARED_SOURCE NEW_BINARY' >&2; exit 2; }
root=$(cd -- "$(dirname -- "$0")" && pwd)
source_tree=$(realpath "$1")
binary=$(realpath -m "$2")
[[ ! -e $binary && ! -e $binary.json ]] || { echo 'output already exists' >&2; exit 2; }
python3 "$root/verify-prepared.py" "$source_tree"
(cd "$source_tree" && GOWORK=off CGO_ENABLED=0 go test -c -o "$binary" ./test/e2e)
python3 - "$source_tree" "$binary" <<'PY'
import hashlib,json,sys
from pathlib import Path
src,binary=map(Path,sys.argv[1:])
Path(str(binary)+'.json').write_text(json.dumps({'binarySHA256':hashlib.sha256(binary.read_bytes()).hexdigest(),'runnerMetadataSHA256':hashlib.sha256((src/'vmctl-weave-runner.json').read_bytes()).hexdigest()},indent=2)+'\n')
PY
