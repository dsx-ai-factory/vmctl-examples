#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Builds the pinned RMS API server image, pushes it to the cluster registry
# and stages the matching rack-manager chart. Prints the environment that
# NICo's setup.sh reads to install them.
set -euo pipefail

if [ "$#" -ne 3 ]; then
  echo "usage: $0 SOURCE_DIRECTORY REGISTRY CHART_DIRECTORY" >&2
  exit 2
fi
source_dir=$1
registry=$2
chart_parent=$3

. "$source_dir/source.env"
work_dir=$(mktemp -d /tmp/nvlink-rms-build.XXXXXX)
trap 'rm -rf -- "$work_dir"' EXIT
curl --fail --location --silent --show-error --retry 3 \
  "$NV_RMS_ARCHIVE_URL" --output "$work_dir/nv-rms.tar.gz"
printf '%s  %s\n' "$NV_RMS_ARCHIVE_SHA256" "$work_dir/nv-rms.tar.gz" | sha256sum --check >&2
tar -xzf "$work_dir/nv-rms.tar.gz" -C "$work_dir"
workspace=$work_dir/nv-rms-$NV_RMS_COMMIT
test -f "$workspace/helm/Chart.yaml"

tag=${NV_RMS_COMMIT:0:12}
image=$registry/rms-api
docker build --file "$source_dir/Containerfile" --tag "$image:$tag" "$workspace" >&2
docker push "$image:$tag" >&2

install -d -m 0755 "$chart_parent"
rm -rf "$chart_parent/helm"
cp -R "$workspace/helm" "$chart_parent/helm"

printf 'NICO_RMS_CHART=%q\nNICO_RMS_IMAGE_REPO=%q\nNICO_RMS_IMAGE_TAG=%q\n' \
  "$chart_parent/helm" "$image" "$tag"
