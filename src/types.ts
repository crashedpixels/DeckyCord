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
  avatar?: string | null;
  self_mute: boolean;
  self_deaf: boolean;
  mute: boolean;
  deaf: boolean;
  volume: number;
  local_mute: boolean;
  speaking?: boolean;
}

export interface VoiceChannel {
  id: string;
  name: string;
  guild_id: string | null;
  participants: VoiceParticipant[];
}

/** A direct or group call waiting for an answer. */
export interface IncomingCall {
  channel_id: string; // empty for a test
  name: string;
  avatar: string | null;
  buttons?: boolean; // the backend can read the controller
  answering?: boolean;
  error?: string | null;
}

export interface DeckyCordStatus {
  state: ConnectionState;
  message: string;
  user: DiscordUser | null;
  voice_settings: VoiceSettings | null;
  voice_channel: VoiceChannel | null;
  voice_connection: string | null;
  /** Channels and direct messages that sent a notification, newest first. */
  recent: { id: string; name: string }[];
  call: IncomingCall | null;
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

export interface DeckyCordSettings {
  client_id: string;
  has_client_secret: boolean;
  redirect_uri: string;
  authorized: boolean;
  discord_app: "auto" | "flatpak" | "native";
  auto_launch: boolean;
  discord_start: string;
  notify_messages: boolean;
  notify_current_server_only: boolean;
  notify_always_dms: boolean;
  notify_calls: boolean;
  current_guild: string;
  favorite_guilds: string[];
  overlay_enabled: boolean;
  overlay_position: OverlayPosition;
  overlay_size: number;
  overlay_opacity: number;
  overlay_names: boolean;
  overlay_speaking_only: boolean;
}

export type OverlayPosition = "top-left" | "top-right" | "bottom-left" | "bottom-right";

export interface OverlayState {
  people: VoiceParticipant[]; // empty while there is nothing to show
  more: number; // how many did not fit
  speaking: string[];
  call: IncomingCall | null;
  look: { position: OverlayPosition; size: number; opacity: number; names: boolean };
}

export interface Result {
  ok: boolean;
  error?: string;
}
