#!/usr/bin/env bash
set -euo pipefail

# 1. Build frontend
pnpm install
pnpm run typecheck
pnpm run build

# 2. Build standalone Rust voice sidecar (if cargo is installed)
mkdir -p bin
if command -v cargo >/dev/null 2>&1; then
  echo "Building standalone Rust voice sidecar (bin/deckycord-voice)..."
  (cd voice-sidecar && cargo build --release --locked)
  cp voice-sidecar/target/release/deckycord-voice bin/deckycord-voice
  chmod +x bin/deckycord-voice
else
  echo "WARNING: 'cargo' (Rust) not found — skipping bin/deckycord-voice build."
  echo "Install Rust (https://rustup.rs) or build via GitHub Actions to enable standalone Game Mode voice."
fi

# 3. Package ZIP ready for Decky Loader -> Developer -> Install Plugin from ZIP File
rm -rf out DeckyCord-installable.zip
mkdir -p out/DeckyCord
cp -r plugin.json package.json main.py dist LICENSE README.md out/DeckyCord/
if [ -f bin/deckycord-voice ]; then
  mkdir -p out/DeckyCord/bin
  cp bin/deckycord-voice out/DeckyCord/bin/
fi

if command -v zip >/dev/null 2>&1; then
  (cd out && zip -r ../DeckyCord-installable.zip DeckyCord)
else
  python3 -c 'import shutil; shutil.make_archive("DeckyCord-installable", "zip", "out", "DeckyCord")'
fi
rm -rf out

echo "Created DeckyCord-installable.zip — ready for Decky Loader Developer ZIP install!"
