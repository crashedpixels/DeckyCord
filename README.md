# DummyCord — Discord controller for SteamOS Game Mode

**DummyCord** is a [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin that lets you control the **official Discord app** from the Steam Quick Access Menu, without leaving your game. It works in Game Mode (Gamescope) on SteamOS and similar distributions.

DummyCord does **not** log in to Discord or talk to Discord's servers itself. It starts the official Discord desktop app in the background and controls it through **Discord's local RPC interface**. That's the same interface used by the Elgato Stream Deck Discord plugin and Discord StreamKit. Discord handles your login, messages and voice. DummyCord is the remote control.

## Features

- **Voice:** join and leave voice channels, see who's in the channel and who's speaking, and mute or deafen.
- **Audio:** choose your microphone and output device and set their volumes. These are Discord's own voice settings.
- **Channel preview:** read a text channel's recent messages, with live updates (read-only). **Reply in Discord** switches the Discord app to that channel so you can type there.
- **Notifications:** Discord's message notifications appear as Steam toasts.
- **Background Discord:** Discord is started minimized automatically when needed.
- **Favorite servers:** pin servers to the top of the list.

### Limitations (by design of Discord's RPC)
- No sending messages from the quick menu. Discord's RPC has no command for it, so use **Reply in Discord**.
- Discord treats RPC as a private beta. Apps can use it for their own developers and testers. That's why each user connects DummyCord with their own free Discord application (below).

## Setup

You only do this once. Do it in Desktop Mode or from a phone or PC.

1. Install **Discord** and sign in once. On CachyOS/Arch run `sudo pacman -S discord`. On SteamOS use the Discover store (Flatpak) and set **Which Discord to use** to Flatpak in DummyCord's settings.
2. Go to <https://discord.com/developers/applications>, click **New Application** and name it e.g. `DummyCord`.
3. Open **OAuth2**:
   - copy the **Client ID**
   - reset the **Client Secret** and copy it
   - add `http://localhost` under **Redirects** and save
4. In Game Mode, open DummyCord in the Quick Access Menu, then **Set up DummyCord**. Paste the Client ID and Secret, then press **Save & connect**.
5. Discord shows an **Authorize** prompt. Press the Steam button, switch to Discord and approve it. DummyCord remembers this. You won't be asked again unless you press **Authorize again**.

**Arch/CachyOS tip:** if Discord ever won't start in Game Mode, it's probably showing its "update available" window, which you can't see there. Press **Fix "update available" blocking Discord (Arch)** in DummyCord's settings. It sets Discord's own `SKIP_HOST_UPDATE` option in `~/.config/discord/settings.json`.

Your Client Secret and tokens are stored only on the device, in Decky's settings folder (file mode 600).

## Build & install

Prerequisites: Node.js 18+ and `pnpm` (`npm install -g pnpm@9`).

```bash
./package-zip.sh
```

Then in Decky: **Settings → Developer → Install Plugin from ZIP File** → `DummyCord-installable.zip`.

GitHub Actions runs the tests, builds the ZIP on every push, and publishes a release with the ZIP when you push a `v*` tag.

## Development

```bash
pnpm install
pnpm run typecheck && pnpm run build
python -m pip install aiohttp
python -m unittest discover -s tests -v   # backend tests against a fake Discord RPC socket
```

## Project structure

```text
main.py                     # Backend: Discord process management + local RPC client
src/index.tsx               # Quick Access Menu panel
src/components/VoicePanel.tsx
src/components/ChannelModal.tsx   # Read-only channel view
src/components/SettingsModal.tsx  # Setup, Discord app, notifications, audio
tests/test_rpc.py           # Tests with a fake Discord RPC server
```

DummyCord is the test build of the DeckyCord rebuild. It installs as a separate plugin (`DummyCord`, with its own settings folder), so it can sit next to an existing DeckyCord install. The previous version, which logged in to a Discord account directly, is kept on the `legacy-user-client` branch.
