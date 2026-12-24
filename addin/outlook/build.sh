#!/usr/bin/env bash
# Rebuild launchevent.bundle.js from src/launchevent.js with the pinned MSAL (package-lock.json).
# Needs Node 20+. Self-hosted installs don't run this; the bundle is committed.
set -euo pipefail
cd "$(dirname "$0")"
npm ci --ignore-scripts --no-audit --no-fund
npx --no-install esbuild src/launchevent.js --bundle --format=iife --target=es2017 --minify \
  --legal-comments=eof --outfile=launchevent.bundle.js.tmp
{
  printf '/* SignOps Outlook add-in. Source: addin/outlook/src/launchevent.js sha256=%s; @azure/msal-browser %s (MIT). Built by addin/outlook/build.sh. */\n' \
    "$(sha256sum src/launchevent.js | cut -d' ' -f1)" \
    "$(node -p "require('./node_modules/@azure/msal-browser/package.json').version")"
  cat launchevent.bundle.js.tmp
} > launchevent.bundle.js
rm -f launchevent.bundle.js.tmp
echo "built launchevent.bundle.js ($(wc -c < launchevent.bundle.js) bytes)"
