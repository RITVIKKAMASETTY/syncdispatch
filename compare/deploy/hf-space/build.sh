#!/usr/bin/env bash
# Assemble the Hugging Face Space folder (default: compare/deploy/hf-space/out).
# Contents: app.py, osrm_fetch.py, README.md, requirements.txt, backend/{hs,models}, osrm/{dry,rain}.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
COMPARE="$(cd "$HERE/../.." && pwd)"
OUT="${1:-$HERE/out}"
rm -rf "$OUT"
mkdir -p "$OUT/backend" "$OUT/osrm"
cp "$HERE"/{app.py,osrm_fetch.py,README.md,requirements.txt} "$OUT/"
rsync -a --exclude __pycache__ --exclude train_eta.py "$COMPARE/backend/hs" "$OUT/backend/"
rsync -a "$COMPARE/backend/models" "$OUT/backend/"
for p in dry rain; do
  rsync -a --exclude build.log --exclude profile "$COMPARE/../data/osrm/$p/" "$OUT/osrm/$p/"
done
printf '*.osrm* filter=lfs diff=lfs merge=lfs -text\n' > "$OUT/.gitattributes"
du -sh "$OUT"
