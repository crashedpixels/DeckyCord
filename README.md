# DeckyCord — Discord controller for SteamOS Game Mode

**DeckyCord** is a [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin that lets you control the **official Discord app** from the Steam Quick Access Menu, without leaving your game. It works in Game Mode (Gamescope) on SteamOS and similar distributions.

DeckyCord does **not** log in to your Discord account or act in place of the Discord app. It only contacts Discord's servers itself to finish the one-time approval and to load profile pictures. It starts the official Discord desktop app in the background and controls it through **Discord's local RPC interface**. That's the same interface used by the Elgato Stream Deck Discord plugin and Discord StreamKit. Discord handles your login, messages and voice. DeckyCord is the remote control.

## Features

- **Voice:** join and leave voice channels, see who's in the channel and who's speaking, and mute or deafen. Press someone in the call to change how loud they are for you, or mute them just for you. It's Discord's own setting, so Discord remembers it.
- **Audio:** choose your microphone and output device and set their volumes. These are Discord's own voice settings.
- **Channel preview:** read a text channel's recent messages, with live updates (read-only). **Reply in Discord** switches the Discord app to that channel so you can type there.
- **Calls:** a popup when someone calls you directly or in a group, also over games. Hold **Select + A** to answer or **Select + B** to decline (the popup shows them as they are on your controller), or use the buttons at the top of the menu.
- **Voice overlay:** who's in the call, who's muted and who's talking, in a corner of the screen, also over games. Set the corner, size and opacity, or show only whoever is talking.
- **Notifications:** Discord's message notifications appear as Steam toasts, from every server or only the one you have open. **Recent messages** opens the channels and direct messages they came from.
- **Background Discord:** Discord is started minimized automatically when needed.
- **Favorite servers:** pin servers to the top of the list.
- **Backup:** save your settings to a file and load them again. Your Discord connection is never in the file.

### Limitations (by design of Discord's RPC)
- No sending messages from the quick menu. Discord's RPC has no command for it, so use **Reply in Discord**.
- No event for calls. DeckyCord goes by the "started a call" message, so a call shows only if Discord would notify you about it (not in Do Not Disturb, for example). To answer or decline, it presses Discord's own shortcut (Ctrl+Enter or Esc) in Discord's window. That needs Discord to run in X11 (as it does in Game Mode) and `python3`.
- Discord treats RPC as a private beta. Apps can use it for their own developers and testers. That's why each user connects DeckyCord with their own free Discord application (below).

## Setup

You only do this once. Do it in Desktop Mode or from a phone or PC.

1. Install **Discord** and sign in once. On CachyOS/Arch run `sudo pacman -S discord`. On SteamOS use the Discover store. DeckyCord finds either one.
2. Go to <https://discord.com/developers/applications>, click **New Application** and name it e.g. `DeckyCord`.
3. Open **OAuth2**:
   - copy the **Client ID**
   - reset the **Client Secret** and copy it
   - add `http://localhost` under **Redirects** and save
4. In Game Mode, open DeckyCord in the Quick Access Menu, then **Set up DeckyCord**. Paste the Client ID and Secret, then press **Save and connect**.
5. Discord shows an **Authorize** prompt. Press the Steam button, switch to Discord and approve it. DeckyCord remembers this. You won't be asked again unless you press **Authorize again**.

**Arch/CachyOS tip:** if Discord ever won't start in Game Mode, it's probably showing its "update available" window, which you can't see there. Press **Fix "update available" blocking Discord (Arch)** in DeckyCord's settings. It sets Discord's own `SKIP_HOST_UPDATE` option in `~/.config/discord/settings.json`.

Your Client Secret and tokens are stored only on the device, in Decky's settings folder (file mode 600).

## Build & install

Prerequisites: Node.js 18+ and `pnpm` (`npm install -g pnpm@9`).

```bash
./package-zip.sh
```

Then in Decky: **Settings → Developer → Install Plugin from ZIP File** → `DeckyCord-installable.zip`.

GitHub Actions runs the tests and builds the ZIP on every push to `main`. For a version tag such as `v2.0.0` it also adds the ZIP to the release. Release notes can come from `release-notes/<tag>.md`.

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
discord_keys.py             # Presses Discord's shortcuts to answer or decline a call
src/index.tsx               # Quick Access Menu panel
src/components/VoicePanel.tsx     # Mute, deafen and who is in the call
src/components/VoiceOverlay.tsx   # Who is in the call, on top of everything
src/controllers.tsx         # Button symbols for the controller in use
src/components/CallCard.tsx       # The popup for a call and its buttons
src/components/CallSettings.tsx
src/components/OverlaySettings.tsx
src/composition.tsx         # Lets the overlay show over a running game
src/components/ChannelModal.tsx   # Read-only channel view
src/components/SettingsModal.tsx  # Setup, Discord app, notifications, audio
tests/test_rpc.py           # Tests with a fake Discord RPC server
```

## Coming from version 1

Version 1 signed in with your Discord account's own token, which Discord doesn't allow and can close accounts for. Version 2 doesn't, and removes that token from its settings the first time it starts. The token itself stays valid until you change your Discord password, so do that too.

Sending messages, the full list of direct messages and "Move Call Here" are gone: the official connection doesn't offer them. The old code is kept on the `legacy-user-client` branch.
