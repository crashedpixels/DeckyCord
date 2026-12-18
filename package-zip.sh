#!/usr/bin/env bash
set -euo pipefail

pnpm install --frozen-lockfile
pnpm run typecheck
pnpm run build

rm -rf out DeckyCord-installable.zip
mkdir -p out/DeckyCord
cp -r plugin.json package.json main.py dist LICENSE README.md out/DeckyCord/

if command -v zip >/dev/null 2>&1; then
  (cd out && zip -r ../DeckyCord-installable.zip DeckyCord)
else
  python3 -c 'import shutil; shutil.make_archive("DeckyCord-installable", "zip", "out", "DeckyCord")'
fi
rm -rf out

echo "Created DeckyCord-installable.zip - install via Decky Settings > Developer > Install Plugin from ZIP."
