import { addEventListener, callable, removeEventListener } from "@decky/api";
import type {
  DeckyCordSettings,
  DeckyCordStatus,
  DiscordChannel,
  DiscordGuild,
  DiscordMessage,
  OverlayState,
  Result,
} from "./types";

export const getStatus = callable<[], DeckyCordStatus>("get_status");
export const getSettings = callable<[], DeckyCordSettings>("get_settings");
export const saveSetup = callable<
  [clientId: string, clientSecret: string, redirectUri: string],
  Result & { settings?: DeckyCordSettings }
>("save_setup");
export const updateSettings = callable<
  [settings: Partial<DeckyCordSettings>],
  Result & { settings?: DeckyCordSettings }
>("update_settings");
export const resetAuthorization = callable<[], Result>("reset_authorization");
export const reconnect = callable<[], Result>("reconnect");

export const getGuilds = callable<[], Result & { guilds?: DiscordGuild[] }>("get_guilds");
export const getChannels = callable<[guildId: string], Result & { channels?: DiscordChannel[] }>(
  "get_channels"
);
export const openChannel = callable<
  [channelId: string],
  Result & { channel?: { id: string; name: string }; messages?: DiscordMessage[] }
>("open_channel");
export const closeChannel = callable<[], Result>("close_channel");
export const showInDiscord = callable<[channelId: string], Result>("show_in_discord");

export const joinVoice = callable<[channelId: string], Result>("join_voice");
export const leaveVoice = callable<[], Result>("leave_voice");
export const answerCall = callable<[how: string], Result>("answer_call");
export const ignoreCall = callable<[], Result>("ignore_call");
export const testStart = callable<[], Result>("test_start");
export const testCall = callable<[], Result>("test_call");
export const callReport = callable<[], { notice: string; answer: string; buttons: string; start: string; testing: boolean }>("call_report");
export const setVoiceSettings = callable<
  [
    changes: {
      mute?: boolean;
      deaf?: boolean;
      input?: { device_id?: string; volume?: number };
      output?: { device_id?: string; volume?: number };
    }
  ],
  Result
>("set_voice_settings");
/** One person's volume for you, up to 200. The same setting as in Discord's right-click menu. */
export const setUserVoice = callable<[userId: string, changes: { volume?: number; mute?: boolean }], Result>("set_user_voice");
export const getUserHome = callable<[], string>("get_user_home");
export const exportSettings = callable<[], Result & { path?: string }>("export_settings");
export const importSettings = callable<[path: string], Result & { settings?: DeckyCordSettings }>("import_settings");
export const getOverlay = callable<[], OverlayState>("get_overlay");

export const launchDiscord = callable<[], Result>("launch_discord");
export const skipDiscordHostUpdate = callable<[], Result & { changed?: boolean; path?: string }>(
  "skip_discord_host_update"
);
export const stopDiscord = callable<[], Result>("stop_discord");

function listen<T>(event: string, cb: (payload: T) => void): () => void {
  addEventListener(event, cb);
  return () => removeEventListener(event, cb);
}

export const onStatus = (cb: (s: DeckyCordStatus) => void) => listen("deckycord_status", cb);
export const onOverlay = (cb: (o: OverlayState) => void) => listen("deckycord_overlay", cb);
export const onMessage = (cb: (m: DiscordMessage) => void) => listen("deckycord_message", cb);
export const onMessageUpdate = (cb: (m: DiscordMessage) => void) =>
  listen("deckycord_message_update", cb);
export const onMessageDelete = (cb: (m: DiscordMessage) => void) =>
  listen("deckycord_message_delete", cb);
export const onNotification = (
  cb: (n: { title: string; body: string; channel_id: string | null }) => void
) => listen("deckycord_notification", cb);
