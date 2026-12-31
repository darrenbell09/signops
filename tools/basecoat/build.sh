#!/usr/bin/env bash
# Compile Basecoat (selected components) into static/basecoat.css. Requires npm install in this dir.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
OUT="$(cd "$ROOT/../.." && pwd)/static/basecoat.css"
cd "$ROOT"
[[ -d node_modules/basecoat-css ]] || npm ci --ignore-scripts --no-audit --no-fund
npx --no-install @tailwindcss/cli -i ./src/input.css -o "$OUT" --minify
echo "Wrote $OUT ($(wc -c < "$OUT") bytes)"
