#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

# Use pnpm if installed, otherwise run it through npx (needs Node.js + npm:
#   CachyOS/Arch: sudo pacman -S nodejs npm)
if command -v pnpm >/dev/null 2>&1; then
  PNPM=(pnpm)
elif command -v npx >/dev/null 2>&1; then
  PNPM=(npx --yes pnpm@9)
else
  echo "Node.js is required. On CachyOS/Arch run: sudo pacman -S nodejs npm" >&2
  exit 1
fi

"${PNPM[@]}" install --frozen-lockfile
"${PNPM[@]}" run typecheck
"${PNPM[@]}" run build

rm -rf out DeckyCord-installable.zip
mkdir -p out/DeckyCord
cp -r plugin.json package.json main.py discord_keys.py dist LICENSE README.md out/DeckyCord/

if command -v zip >/dev/null 2>&1; then
  (cd out && zip -r ../DeckyCord-installable.zip DeckyCord)
else
  python3 -c 'import shutil; shutil.make_archive("DeckyCord-installable", "zip", "out", "DeckyCord")'
fi
rm -rf out

echo "Created DeckyCord-installable.zip - install via Decky Settings > Developer > Install Plugin from ZIP."
