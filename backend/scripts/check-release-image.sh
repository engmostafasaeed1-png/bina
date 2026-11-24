#!/usr/bin/env bash
# Usage: check-release-image.sh <image>
# Fails if ANY layer of the image (not just the merged filesystem) holds the dev public key,
# dev_keys.py, a .pem file, or a dev-flavoured app/licensing/_build.py.
set -euo pipefail
image="$1"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
docker save "$image" | tar -x -C "$work"
layers=0
bad=0
while IFS= read -r blob; do
  tar -tf "$blob" >/dev/null 2>&1 || continue   # config/manifest JSON are not tars
  layers=$((layers + 1))
  if tar -tf "$blob" | grep -E -e '(^|/)dev_keys\.py$' -e '(^|/)app/.*\.pem$' -e 'dev-private\.pem'; then
    echo "forbidden file in layer $blob" >&2; bad=1
  fi
  # grep -c reads the whole stream. An early-exit `grep -q` would SIGPIPE tar and, under
  # pipefail, report the layer clean exactly when the key sits before 64 KB+ of other content.
  if [ "$(grep -a -c 'MCowBQYDK2VwAyEADdvAN0Hlj' < <(tar -xOf "$blob" 2>/dev/null) || true)" -gt 0 ]; then
    echo "dev public key bytes in layer $blob" >&2; bad=1
  fi
  # In a layer the file sits under the image WORKDIR (app/app/licensing/_build.py), so match
  # any prefix.
  if [ "$(grep -c '= "dev"' < <(tar -xOf "$blob" --wildcards '*app/licensing/_build.py' 2>/dev/null) || true)" -gt 0 ]; then
    echo "dev _build.py in layer $blob" >&2; bad=1
  fi
done < <(find "$work" -type f)
test "$layers" -gt 0 || { echo "no layers found" >&2; exit 1; }
test "$bad" -eq 0
echo "release image clean across $layers layer(s)"
