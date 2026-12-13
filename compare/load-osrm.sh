#!/usr/bin/env bash
# Copy the main project's OSRM road data (../data/osrm/{dry,rain}) into Docker named volumes.
# Named volumes live on the internal disk, so OSRM keeps working if the external drive is unplugged
# or remounted. Uses `docker cp` (no folder mount). Run once, or again after rebuilding map data.
set -euo pipefail
cd "$(dirname "$0")"
IMG=ghcr.io/project-osrm/osrm-backend:v26.11.0-arm64-debian@sha256:d0aca1e4183ddb2ec4af56a6b5bfc9a2c47acac2baf30b8a907e4a2e937160ce
for p in dry rain; do
  vol="hyperspeed-compare_osrm-$p"
  docker volume create "$vol" >/dev/null
  cid=$(docker create -v "$vol":/data "$IMG" true)
  docker cp "../data/osrm/$p/." "$cid":/data/
  docker rm "$cid" >/dev/null
  echo "loaded $p -> volume $vol"
done
