import { FC, useEffect, useState } from "react";
import {
  ButtonItem,
  PanelSection,
  PanelSectionRow,
  showModal,
  staticClasses,
} from "@decky/ui";
import { definePlugin, toaster } from "@decky/api";
import { FaCog, FaDiscord, FaHashtag, FaServer, FaStar, FaRegStar, FaVolumeUp } from "react-icons/fa";
import { getChannels, getGuilds, getSettings, getStatus, joinVoice, onNotification, onStatus, updateSettings } from "./api";
import { ChannelModal } from "./components/ChannelModal";
import { SettingsModal } from "./components/SettingsModal";
import { VoicePanel } from "./components/VoicePanel";
import type { DummyCordStatus, DiscordChannel, DiscordGuild } from "./types";

const INITIAL: DummyCordStatus = {
  state: "connecting",
  message: "Loading...",
  user: null,
  voice_settings: null,
  voice_channel: null,
  voice_connection: null,
};

let lastGuildId: string | null = null;

const Content: FC = () => {
  const [status, setStatus] = useState<DummyCordStatus>(INITIAL);
  const [guilds, setGuilds] = useState<DiscordGuild[]>([]);
  const [guildId, setGuildId] = useState<string | null>(lastGuildId);
  const [channels, setChannels] = useState<DiscordChannel[]>([]);
  const [favorites, setFavorites] = useState<string[]>([]);
  const [listError, setListError] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [loadingChannels, setLoadingChannels] = useState(false);

  useEffect(() => {
    getStatus().then(setStatus);
    getSettings().then((s) => setFavorites(s.favorite_guilds));
    return onStatus(setStatus);
  }, []);

  const connected = status.state === "connected";

  useEffect(() => {
    if (!connected) return;
    getGuilds().then((res) => {
      setListError(res.ok ? null : res.error || "Could not load servers.");
      const list = res.guilds || [];
      setGuilds(list);
      if (list.length && (!guildId || !list.some((g) => g.id === guildId))) setGuildId(list[0].id);
    });
  }, [connected]);

  useEffect(() => {
    lastGuildId = guildId;
    if (!connected || !guildId) return setChannels([]);
    setChannels([]);
    setLoadingChannels(true);
    getChannels(guildId)
      .then((res) => {
        setListError(res.ok ? null : res.error || "Could not load channels.");
        setChannels(res.channels || []);
      })
      .catch((e) => setListError(String(e)))
      .finally(() => setLoadingChannels(false));
  }, [connected, guildId]);

  const openSettings = () => showModal(<SettingsModal status={status} />);
  const isFav = guildId ? favorites.includes(guildId) : false;
  const toggleFav = async () => {
    if (!guildId) return;
    const next = isFav ? favorites.filter((g) => g !== guildId) : [...favorites, guildId];
    setFavorites(next);
    await updateSettings({ favorite_guilds: next });
  };

  const currentGuild = guilds.find((g) => g.id === guildId);
  const voiceChannels = channels.filter((c) => c.is_voice);
  const textChannels = channels.filter((c) => !c.is_voice);

  return (
    <>
      <PanelSection>
        <PanelSectionRow>
          <div style={{ fontSize: "12px", lineHeight: "18px" }}>
            <b>{connected && status.user ? status.user.global_name : "Discord"}</b>
            <div style={{ opacity: 0.8 }}>{status.message}</div>
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={openSettings}>
            <FaCog style={{ marginRight: 8 }} />
            {status.state === "setup" ? "Set up DummyCord" : "Settings & audio"}
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      {connected && <VoicePanel status={status} />}

      {connected && (listError || guilds.length === 0 || loadingChannels) && (
        <PanelSection title="Servers">
          <PanelSectionRow>
            <div style={{ fontSize: "12px", color: listError ? "#ed4245" : undefined }}>
              {listError || (loadingChannels ? "Loading channels..." : "Loading servers...")}
            </div>
          </PanelSectionRow>
        </PanelSection>
      )}

      {connected && guilds.length > 0 && (
        <PanelSection title="Servers">
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => setPicking(!picking)}>
              <FaServer style={{ marginRight: 8 }} />
              {currentGuild ? currentGuild.name : "Choose a server"}
              {picking ? " ▲" : " ▼"}
            </ButtonItem>
          </PanelSectionRow>
          {picking &&
            guilds.map((g) => (
              <PanelSectionRow key={g.id}>
                <ButtonItem
                  layout="below"
                  onClick={() => {
                    lastGuildId = g.id;
                    setGuildId(g.id);
                    setPicking(false);
                  }}
                >
                  {favorites.includes(g.id) ? "★ " : ""}
                  {g.name}
                  {g.id === guildId ? " ✓" : ""}
                </ButtonItem>
              </PanelSectionRow>
            ))}
          {!picking && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={toggleFav}>
              {isFav ? <FaStar style={{ marginRight: 8 }} /> : <FaRegStar style={{ marginRight: 8 }} />}
              {isFav ? "Unfavorite server" : "Favorite server"}
            </ButtonItem>
          </PanelSectionRow>
          )}
          {!picking && voiceChannels.map((c) => (
            <PanelSectionRow key={c.id}>
              <ButtonItem
                layout="below"
                onClick={async () => {
                  const r = await joinVoice(c.id);
                  if (!r.ok) toaster.toast({ title: "DummyCord", body: r.error || "Could not join." });
                }}
              >
                <FaVolumeUp style={{ marginRight: 8 }} />
                {c.name}
                {status.voice_channel?.id === c.id ? " (connected)" : ""}
              </ButtonItem>
            </PanelSectionRow>
          ))}
          {!picking && textChannels.map((c) => (
            <PanelSectionRow key={c.id}>
              <ButtonItem
                layout="below"
                onClick={() => showModal(<ChannelModal channelId={c.id} channelName={c.name} />)}
              >
                <FaHashtag style={{ marginRight: 8 }} />
                {c.name}
              </ButtonItem>
            </PanelSectionRow>
          ))}
        </PanelSection>
      )}
    </>
  );
};

export default definePlugin(() => {
  // Registered for the plugin's lifetime so toasts show even when the menu is closed.
  const unsubNotify = onNotification((n) => {
    toaster.toast({ title: n.title, body: n.body || "New message" });
  });
  return {
    name: "DummyCord",
    titleView: <div className={staticClasses.Title}>DummyCord</div>,
    content: <Content />,
    icon: <FaDiscord />,
    onDismount() {
      unsubNotify();
    },
  };
});
