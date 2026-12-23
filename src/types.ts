export interface DiscordUser {
  id: string;
  username: string;
  global_name: string;
  avatar: string | null;
}

export interface DiscordGuild {
  id: string;
  name: string;
  icon: string | null;
}

export interface DiscordChannel {
  id: string;
  guild_id: string | null;
  name: string;
  /** 0 = Text, 1 = DM, 2 = Voice, 3 = Group DM, 4 = Category, 5 = Announcement, 13 = Stage */
  type: number;
  position: number;
  parent_id: string | null;
}

export interface DiscordAttachment {
  filename: string;
  url: string;
}

export interface DiscordMessage {
  id: string;
  channel_id: string;
  guild_id: string | null;
  author_id: string;
  author_name: string;
  content: string;
  timestamp: string;
  attachments: DiscordAttachment[];
}

export interface VoiceParticipant {
  user_id: string;
  channel_id: string;
  guild_id: string;
  username: string;
  self_mute: boolean;
  self_deaf: boolean;
  mute: boolean;
  deaf: boolean;
}

export interface ActiveVoiceState {
  guild_id: string | null;
  channel_id: string | null;
  channel_name: string | null;
  self_mute: boolean;
  self_deaf: boolean;
}

export interface DiscordStatus {
  connected: boolean;
  status: string;
  last_error?: string | null;
  user: DiscordUser | null;
  active_voice: ActiveVoiceState;
  companion_running?: boolean;
  voice_engine_available?: boolean;
  voice_engine_state?: string;
  voice_engine_error?: string | null;
}

export interface DeckyCordSettings {
  token?: string;
  has_token: boolean;
  masked_token: string;
  auth_mode: "bot" | "user";
  companion_app: "native" | "discord" | "vesktop" | "none";
  auto_launch_companion: boolean;
  voice_volume: number;
  notify_messages: boolean;
  notify_current_server_only: boolean;
  notify_always_dms: boolean;
  favorite_guilds: string[];
  /** Lets DummyDeck mute, deafen, join and leave over the local network */
  deck_api: boolean;
  deck_api_code: string;
  deck_api_address: string;
  deck_api_port: number;
  deck_api_error: string | null;
}

export interface UpdateSettingsResult {
  ok: boolean;
  error?: string;
  settings?: DeckyCordSettings;
}

export interface QrAuthEvent {
  state: "idle" | "starting" | "qr" | "scanned" | "success" | "error" | "cancelled";
  url?: string;
  username?: string;
  error?: string;
}

export interface AudioDevice {
  name: string;
  description: string;
  is_default: boolean;
}

export interface AudioDevicesResult {
  sinks: AudioDevice[];
  sources: AudioDevice[];
}
