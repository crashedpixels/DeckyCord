import { callable, addEventListener, removeEventListener } from "@decky/api";
import type {
  AudioDevicesResult,
  DeckyCordSettings,
  DiscordChannel,
  DiscordGuild,
  DiscordMessage,
  DiscordStatus,
  QrAuthEvent,
  UpdateSettingsResult,
  VoiceParticipant,
} from "./types";

export const getStatus = callable<[], DiscordStatus>("get_status");
export const connectDiscord = callable<[], { ok: boolean; error?: string }>("connect");
export const disconnectDiscord = callable<[], { ok: boolean }>("disconnect");
export const logoutDiscord = callable<
  [],
  { ok: boolean; settings?: DeckyCordSettings }
>("logout");

export const getSettings = callable<[], DeckyCordSettings>("get_settings");
export const updateSettings = callable<
  [Partial<DeckyCordSettings>],
  UpdateSettingsResult
>("update_settings");
export const importLocalSession = callable<
  [],
  { ok: boolean; error?: string; source?: string; username?: string; settings?: DeckyCordSettings }
>("import_local_session");
export const loadTokenFromFile = callable<
  [],
  { ok: boolean; error?: string; settings?: DeckyCordSettings; path?: string }
>("load_token_from_file");

export const startQrLogin = callable<[], { ok: boolean; error?: string }>(
  "start_qr_login"
);
export const cancelQrLogin = callable<[], { ok: boolean }>("cancel_qr_login");
export const getQrState = callable<[], QrAuthEvent>("get_qr_state");

export const loginWithCredentials = callable<
  [string, string],
  {
    ok: boolean;
    mfa_required?: boolean;
    ticket?: string;
    error?: string;
    settings?: DeckyCordSettings;
  }
>("login_with_credentials");

export const submitMfa = callable<
  [string, string],
  { ok: boolean; error?: string; settings?: DeckyCordSettings }
>("submit_mfa");

export const getGuilds = callable<[], DiscordGuild[]>("get_guilds");
export const getChannels = callable<[string], DiscordChannel[]>("get_channels");
export const getDmChannels = callable<[], DiscordChannel[]>("get_dm_channels");

export const getMessages = callable<
  [string, number?],
  { ok: boolean; error?: string; messages: DiscordMessage[] }
>("get_messages");

export const sendMessage = callable<
  [string, string],
  { ok: boolean; error?: string; message?: DiscordMessage }
>("send_message");

export const getVoiceParticipants = callable<[string], VoiceParticipant[]>(
  "get_voice_participants"
);

export const joinVoiceChannel = callable<
  [string, string, string?],
  { ok: boolean; error?: string }
>("join_voice_channel");

export const leaveVoiceChannel = callable<[], { ok: boolean }>("leave_voice_channel");

export const setVoiceState = callable<
  [boolean, boolean],
  { ok: boolean }
>("set_voice_state");

export const setVoiceVolume = callable<[number], { ok: boolean; volume: number }>(
  "set_voice_volume"
);

export const getAudioDevices = callable<[], AudioDevicesResult>("get_audio_devices");
export const setDefaultAudioDevice = callable<
  ["sink" | "source", string],
  { ok: boolean; error?: string }
>("set_default_audio_device");

export const launchCompanionClient = callable<
  [],
  { ok: boolean; error?: string; already_running?: boolean }
>("launch_companion_client");

export const stopCompanionClient = callable<[], { ok: boolean }>(
  "stop_companion_client"
);

export const onDiscordStatus = (cb: (status: DiscordStatus) => void) => {
  addEventListener("discord_status", cb);
  return () => removeEventListener("discord_status", cb);
};

export const onDiscordMessage = (cb: (msg: DiscordMessage) => void) => {
  addEventListener("discord_message", cb);
  return () => removeEventListener("discord_message", cb);
};

export const onMessageUpdated = (cb: (msg: DiscordMessage) => void) => {
  addEventListener("discord_message_update", cb);
  return () => removeEventListener("discord_message_update", cb);
};

export const onMessageDeleted = (
  cb: (ev: { id: string; channel_id: string }) => void
) => {
  addEventListener("discord_message_delete", cb);
  return () => removeEventListener("discord_message_delete", cb);
};

export const onChannelsUpdated = (cb: (ev: { guild_id: string }) => void) => {
  addEventListener("discord_channels_updated", cb);
  return () => removeEventListener("discord_channels_updated", cb);
};

export const onGuildsUpdated = (cb: (guilds: DiscordGuild[]) => void) => {
  addEventListener("discord_guilds_updated", cb);
  return () => removeEventListener("discord_guilds_updated", cb);
};

export const onVoiceStateUpdated = (
  cb: (payload: { guild_id: string; participants: VoiceParticipant[] }) => void
) => {
  addEventListener("discord_voice_state", cb);
  return () => removeEventListener("discord_voice_state", cb);
};

export const onQrAuth = (cb: (ev: QrAuthEvent) => void) => {
  addEventListener("discord_qr_auth", cb);
  return () => removeEventListener("discord_qr_auth", cb);
};
