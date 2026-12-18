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

rm -rf out DummyCord-installable.zip
mkdir -p out/DummyCord
cp -r plugin.json package.json main.py dist LICENSE README.md out/DummyCord/

if command -v zip >/dev/null 2>&1; then
  (cd out && zip -r ../DummyCord-installable.zip DummyCord)
else
  python3 -c 'import shutil; shutil.make_archive("DummyCord-installable", "zip", "out", "DummyCord")'
fi
rm -rf out

echo "Created DummyCord-installable.zip - install via Decky Settings > Developer > Install Plugin from ZIP."
