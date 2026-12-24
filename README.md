# DeckyCord — Discord for SteamOS & Big Picture

**DeckyCord** is a [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin that brings Discord **text channels, direct messages, and voice channels** directly into the SteamOS / Steam Big Picture Quick Access Menu (QAM).

## Features

- **QR Code Sign-In**: Scan a QR code with the Discord mobile app via Discord Remote Auth v2 (no manual token extraction required), plus optional Email/Password/2FA and Bot/User token support.
- **Quick Access Menu (QAM) Integration**: Switch between servers and Direct Messages, with collapsible **Voice Channels** and **Text Channels / Direct Messages** groups.
- **Live Text Chat & DMs**: Real-time Gateway v10 message streaming, message history, auto-expanding composer (`Enter` to send, `Esc` to close), and controller-friendly quick-reply buttons.
- **Smart Notifications**: Configurable SteamOS toast notifications with **Only Notify for Current Server** and **Always Allow DM Notifications** filters.
- **Voice Channel & PipeWire Audio Controls**:
  - Join/leave Discord voice channels, view live channel participants with mute/deafen status, and toggle **Mute Mic**, **Deafen**, and **Leave Voice Channel** from the QAM.
  - Follows Discord's own live updates: a call on another of your devices shows up here with its mute and deafen state, and **Move Call Here** takes it over. Only the device in the call can change its mute.
  - Switch PipeWire output and microphone devices and adjust system output volume from **Settings & Audio**.
  - **Voice Overlay**: shows who's in the call, who's muted or deafened, and who's talking, in a corner of the screen, also over games. Set the corner, size and opacity, or show only whoever is talking, under **Settings & Audio → Overlay**. Who's talking is only known when DeckyCord carries the call itself, not when the call is in the Discord app or on another device.
  - **Voice Companion Support**: Works with **Native Discord** (`/usr/bin/discord`), **Discord Flatpak** (`com.discordapp.Discord`), or **Vesktop Flatpak** (`dev.vencord.Vesktop`) for full E2EE (DAVE) voice audio.

## Project Structure

```text
DeckyCord/
├── .github/workflows/build.yml # CI build & installable ZIP artifact workflow
├── .gitignore
├── LICENSE                     # GPL-3.0 License
├── plugin.json                 # Decky Loader & Decky Store manifest
├── package.json                # Frontend dependencies (@decky/ui, @decky/api)
├── package-zip.sh              # One-command build & Decky ZIP packager
├── rollup.config.js            # @decky/rollup bundler config
├── tsconfig.json               # TypeScript configuration
├── main.py                     # Python backend (Discord REST + Gateway v10 + PipeWire)
└── src/
    ├── index.tsx               # Main QAM plugin entry (definePlugin)
    ├── types.ts                # Shared TypeScript interfaces
    ├── api.ts                  # Typed @decky/api backend calls & event listeners
    ├── composition.ts          # Lets the overlay show over a running game
    └── components/
        ├── ChatModal.tsx       # Text/DM reader & auto-expanding composer modal
        ├── OverlaySettings.tsx # The settings' Overlay tab
        ├── SettingsModal.tsx   # Tabbed Account, Audio & Mic, Notifications, and Overlay modal
        ├── VoiceOverlay.tsx    # Who is in the call, on top of everything
        └── VoicePanel.tsx      # Active voice status, participants & mute/leave controls
```

## Build & Install (Developer ZIP Menu)

### Prerequisites
- Node.js 18+ and `pnpm` (`npm install -g pnpm@9`)
- Decky Loader installed with **Developer Mode** enabled
- `openssl` (for QR Code sign-in) and `pactl` / PipeWire (for audio device switching)

### Package an Installable ZIP
Run the included packaging script:
```bash
chmod +x package-zip.sh
./package-zip.sh
```
This builds `dist/index.js` and outputs `DeckyCord-installable.zip` containing `DeckyCord/{plugin.json,package.json,main.py,dist/,LICENSE,README.md}`.

To install in Decky Loader:
1. Open **Decky Settings -> Developer -> Install Plugin from ZIP File**.
2. Browse to `DeckyCord-installable.zip` and install.

## Publishing to GitHub & Decky Plugin Store

1. **GitHub**:
   - Update `"author"` in `plugin.json` and `package.json` to your GitHub username.
   - Update `"image"` in `plugin.json` to point to your repository's preview banner/icon URL.
   - Push the repository to GitHub (`.gitignore` excludes `node_modules/`, `dist/`, `__pycache__/`, and `settings.json`).
   - GitHub Actions (`.github/workflows/build.yml`) will automatically typecheck, build, and attach `DeckyCord-installable.zip` as a workflow artifact.
2. **Decky Plugin Store**:
   - Tag a release commit on GitHub (e.g., `git tag v1.0.0 && git push origin v1.0.0`). The build adds the ZIP to the release.
   - Release notes come from `release-notes/<tag>.md`, such as `release-notes/v1.0.0.md`. Commit the file before publishing and leave the release's description empty; the build fills it in. A description you write yourself is kept.
   - Submit a PR to [SteamDeckHomebrew/decky-plugin-database](https://github.com/SteamDeckHomebrew/decky-plugin-database) referencing your repository URL and release commit hash.
