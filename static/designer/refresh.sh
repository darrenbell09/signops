#!/usr/bin/env bash
# One-step refresh of the vendored designer from the freeform-canvas branch.
#   bash static/designer/refresh.sh
# Optional:
#   SIGNOPS_DESIGNER_SRC=/path/to/signops-designer bash static/designer/refresh.sh
# Pins whatever commit that branch currently points at, rebuilds static/designer,
# and recopies the designer token files into static/tokens and the console token block.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$(cd "$(dirname "$0")" && pwd)"
BRANCH="cursor/designer-freeform-canvas-03d4"
REPO="https://github.com/darrenbell09/signops-designer"

fail() { echo "error: $*" >&2; exit 1; }

SRC="${SIGNOPS_DESIGNER_SRC:-}"
cleanup=""
if [[ -z "$SRC" ]]; then
  SRC="$(mktemp -d)"
  cleanup="$SRC"
  git clone --quiet --depth 1 --branch "$BRANCH" "$REPO" "$SRC"
fi
trap '[[ -n "$cleanup" ]] && rm -rf "$cleanup"' EXIT

SHA="$(git -C "$SRC" rev-parse HEAD)"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || fail "could not read the designer commit"
git -C "$SRC" cat-file -e "$SHA^{commit}" || fail "designer commit $SHA is missing"

# Keep the pin in the build, the CI workflow, and the token source note.
sed -i "s/^SHA=\".*\"/SHA=\"$SHA\"/" "$OUT/build.sh"
sed -i "s/DESIGNER_SHA: [0-9a-f]\{40\}/DESIGNER_SHA: $SHA/g" "$ROOT/.github/workflows/designer-bundle.yml"
printf '%s\n' \
  "# Copied from signops-designer (source of truth)." \
  "# Keep static/tokens/signops.tokens.{css,json} byte-identical to that commit's tokens/." \
  "# When bumping the designer pin, re-copy those two files and update this SHA." \
  "signops-designer $SHA" > "$ROOT/static/tokens/SOURCE.txt"

git -C "$SRC" show "$SHA:tokens/signops.tokens.css" > "$ROOT/static/tokens/signops.tokens.css"
git -C "$SRC" show "$SHA:tokens/signops.tokens.json" > "$ROOT/static/tokens/signops.tokens.json"
git -C "$SRC" show "$SHA:CREDITS.md" > "$OUT/CREDITS.md"

python3 - "$ROOT" << 'PY'
import json, re, sys
from pathlib import Path
root = Path(sys.argv[1])
css = (root / "static/tokens/signops.tokens.css").read_text()
pairs = re.findall(r"--([\w-]+):\s*([^;]+);", css)
flat = {key: value for key, value in pairs}
(root / "static/tokens.json").write_text(json.dumps(flat, indent=2) + "\n")
styles = (root / "static/styles.css").read_text()
start = styles.index("/* tokens:start")
end = styles.index("/* tokens:end */")
block = ["/* tokens:start — from signops-designer tokens (static/tokens/); keep identical to static/tokens.json. */", ":root {"]
for key, value in pairs:
    block.append(f"  --{key}: {value};")
block.append("}")
styles = styles[:start] + "\n".join(block) + "\n" + styles[end:]
(root / "static/styles.css").write_text(styles)
PY

SIGNOPS_DESIGNER_SRC="$SRC" bash "$OUT/build.sh" --write
python3 - "$OUT" << 'PY'
import sys
from pathlib import Path
out = Path(sys.argv[1])
dest_dir = out / "logo-png"
dest_dir.mkdir(exist_ok=True)
logos = list((out / "assets" / "logos").glob("*.svg")) + [out / "assets" / "logo.svg"]
try:
    import cairosvg
except ImportError:
    missing = [svg.name for svg in logos if not (dest_dir / f"{svg.stem}.png").is_file()]
    if missing:
        raise SystemExit("error: sample logo PNGs are missing and cairosvg is not installed: " + ", ".join(missing))
else:
    for old in dest_dir.glob("*.png"):
        old.unlink()
    for svg in logos:
        cairosvg.svg2png(url=str(svg), write_to=str(dest_dir / f"{svg.stem}.png"), output_width=240)
PY
echo "Pinned signops-designer $SHA from $BRANCH."
echo "Refresh again with: bash static/designer/refresh.sh"
