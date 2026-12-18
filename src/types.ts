export type ConnectionState =
  | "setup"
  | "no_discord"
  | "connecting"
  | "authorizing"
  | "connected"
  | "error";

export interface DiscordUser {
  id: string;
  username: string;
  global_name: string;
  avatar: string | null;
}

export interface AudioDevice {
  id: string;
  name: string;
}

export interface AudioIO {
  device_id: string | null;
  volume: number;
  devices: AudioDevice[];
}

export interface VoiceSettings {
  mute: boolean;
  deaf: boolean;
  input: AudioIO;
  output: AudioIO;
}

export interface VoiceParticipant {
  user_id: string;
  username: string;
  self_mute: boolean;
  self_deaf: boolean;
  mute: boolean;
  deaf: boolean;
  volume: number;
  local_mute: boolean;
  speaking: boolean;
}

export interface VoiceChannel {
  id: string;
  name: string;
  guild_id: string | null;
  participants: VoiceParticipant[];
}

export interface DummyCordStatus {
  state: ConnectionState;
  message: string;
  user: DiscordUser | null;
  voice_settings: VoiceSettings | null;
  voice_channel: VoiceChannel | null;
  voice_connection: string | null;
}

export interface DiscordGuild {
  id: string;
  name: string;
  icon_url: string | null;
}

export interface DiscordChannel {
  id: string;
  name: string;
  type: number;
  is_voice: boolean;
}

export interface DiscordMessage {
  id: string;
  channel_id: string;
  author_id: string;
  author_name: string;
  author_color: string | null;
  content: string;
  timestamp: string;
  attachments: { filename: string; url: string }[];
}

export interface DummyCordSettings {
  client_id: string;
  has_client_secret: boolean;
  redirect_uri: string;
  authorized: boolean;
  discord_app: "auto" | "flatpak" | "native";
  auto_launch: boolean;
  notify_messages: boolean;
  favorite_guilds: string[];
}

export interface Result {
  ok: boolean;
  error?: string;
}
