#!/usr/bin/env bash
# Apply the private iRMC power overlay to the runtime dashboard copy. Idempotent.
#   usage: apply.sh [/workspace/runtime/dashboard]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${1:-/workspace/runtime/dashboard}"
cp "$HERE/or-irmc.js" "$DEST/static/or-irmc.js"

VERSION="$(md5sum "$HERE/or-irmc.js" | cut -c1-8)"
INDEX="$DEST/static/index.html"

if grep -q 'or-irmc\.js' "$INDEX"; then
  sed -i "s#or-irmc\.js[^\"]*#or-irmc.js?v=$VERSION#" "$INDEX"
else
  sed -i "s#</body>#  <script src=\"or-irmc.js?v=$VERSION\"></script>\n</body>#" "$INDEX"
fi
echo "irmc overlay applied to $DEST (asset version $VERSION)"
