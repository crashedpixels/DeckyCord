import { addEventListener, callable, removeEventListener } from "@decky/api";
import type {
  DummyCordSettings,
  DummyCordStatus,
  DiscordChannel,
  DiscordGuild,
  DiscordMessage,
  Result,
} from "./types";

export const getStatus = callable<[], DummyCordStatus>("get_status");
export const getSettings = callable<[], DummyCordSettings>("get_settings");
export const saveSetup = callable<
  [clientId: string, clientSecret: string, redirectUri: string],
  Result & { settings?: DummyCordSettings }
>("save_setup");
export const updateSettings = callable<
  [settings: Partial<DummyCordSettings>],
  Result & { settings?: DummyCordSettings }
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
export const setUserVolume = callable<[userId: string, volume: number], Result>("set_user_volume");

export const launchDiscord = callable<[], Result>("launch_discord");
export const skipDiscordHostUpdate = callable<[], Result & { changed?: boolean; path?: string }>(
  "skip_discord_host_update"
);
export const stopDiscord = callable<[], Result>("stop_discord");

function listen<T>(event: string, cb: (payload: T) => void): () => void {
  addEventListener(event, cb);
  return () => removeEventListener(event, cb);
}

export const onStatus = (cb: (s: DummyCordStatus) => void) => listen("dummycord_status", cb);
export const onMessage = (cb: (m: DiscordMessage) => void) => listen("dummycord_message", cb);
export const onMessageUpdate = (cb: (m: DiscordMessage) => void) =>
  listen("dummycord_message_update", cb);
export const onMessageDelete = (cb: (m: DiscordMessage) => void) =>
  listen("dummycord_message_delete", cb);
export const onNotification = (
  cb: (n: { title: string; body: string; channel_id: string | null }) => void
) => listen("dummycord_notification", cb);
