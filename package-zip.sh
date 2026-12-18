#!/usr/bin/env bash
set -euo pipefail

pnpm install --frozen-lockfile
pnpm run typecheck
pnpm run build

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
