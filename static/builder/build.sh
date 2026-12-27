#!/usr/bin/env bash
# Rebuild dist/builder.js from src/ with pinned deps (package-lock.json).
# Node 20+. Committed dist/ must match a clean rebuild (see builder-bundle.yml).
set -euo pipefail
cd "$(dirname "$0")"
npm ci --ignore-scripts --no-audit --no-fund
node build.mjs