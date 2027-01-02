#!/usr/bin/env bash
# Vendored signops-designer build.
#   bash static/designer/build.sh            verify the committed files against PIN.txt
#   SIGNOPS_DESIGNER_SRC=../signops-designer bash static/designer/build.sh
#                                            rebuild from the pinned commit and compare
#   ... bash static/designer/build.sh --write  rebuild and replace the committed files
#   bash static/designer/refresh.sh          pin the latest cursor/designer-freeform-canvas-03d4 and rebuild
set -euo pipefail
OUT="$(cd "$(dirname "$0")" && pwd)"
SHA="b1fdcaddb7b196bd2586f4f659d084dbfa56dae7"
MODE="${1:-}"

fail() { echo "error: $*" >&2; exit 1; }

manifest() {
  (cd "$1" && find designer.js designer.css LICENSE THIRD_PARTY_NOTICES.md social contact assets -type f | LC_ALL=C sort | xargs sha256sum)
}

verify() {
  grep -qx "signops-designer $SHA" "$OUT/PIN.txt" || fail "PIN.txt does not name $SHA"
  grep -q 'SignOpsDesigner' "$OUT/designer.js" || fail "designer.js lacks SignOpsDesigner"
  grep -q '/static/designer/social/' "$OUT/designer.js" || fail "designer.js lacks local icon paths"
  grep -q '/static/designer/contact/' "$OUT/designer.js" || fail "designer.js lacks local contact icon paths"
  if grep -qiE '\./assets/social/|\./assets/contact/|@usewaypoint|email-builder|sourceMappingURL|readAsDataURL' "$OUT/designer.js"; then
    fail "designer.js contains a forbidden reference"
  fi
  diff <(grep -E '^[0-9a-f]{64}  ' "$OUT/PIN.txt") <(manifest "$OUT") || fail "files differ from PIN.txt"
  echo "Verified designer files for $SHA."
}

SRC="${SIGNOPS_DESIGNER_SRC:-}"
if [[ -z "$SRC" ]]; then
  [[ "$MODE" != "--write" ]] || fail "--write needs SIGNOPS_DESIGNER_SRC"
  verify
  exit 0
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/src" "$tmp/out"
# Export the pinned tree; the checkout itself is never modified.
git -C "$SRC" archive "$SHA" | tar -x -C "$tmp/src"
(cd "$tmp/src" && GIT_CEILING_DIRECTORIES="$tmp" git apply "$OUT/adapter/signops.patch")
cp "$OUT/adapter/signops.ts" "$tmp/src/src/signops.ts"
(cd "$tmp/src" && npm ci --ignore-scripts --no-audit --no-fund && npx --no-install tsc --noEmit && node scripts/build.mjs)

grep -v '^//# sourceMappingURL=' "$tmp/src/dist/designer.js" > "$tmp/out/designer.js"
cp "$tmp/src/dist/designer.css" "$tmp/src/LICENSE" "$tmp/src/THIRD_PARTY_NOTICES.md" "$tmp/out/"
cp -R "$tmp/src/dist/assets/social" "$tmp/out/social"
cp -R "$tmp/src/dist/assets/contact" "$tmp/out/contact"
mkdir "$tmp/out/assets"
# Template art used by the gallery. Social and contact icons are vendored beside it.
(cd "$tmp/src/dist/assets" && find . -mindepth 1 -maxdepth 1 ! -name social ! -name contact -exec cp -R {} "$tmp/out/assets/" \;)

if [[ "$MODE" == "--write" ]]; then
  rm -rf "$OUT/social" "$OUT/contact" "$OUT/assets"
  cp -R "$tmp/out/." "$OUT/"
  {
    echo "signops-designer $SHA"
    echo "Built by build.sh from that commit plus adapter/signops.patch and adapter/signops.ts."
    echo "sha256 of every vendored file:"
    manifest "$OUT"
  } > "$OUT/PIN.txt"
else
  for f in designer.js designer.css LICENSE THIRD_PARTY_NOTICES.md social contact assets; do
    diff -rq "$tmp/out/$f" "$OUT/$f" || fail "$f differs from a clean rebuild"
  done
  echo "Committed designer matches a clean rebuild."
fi
verify
