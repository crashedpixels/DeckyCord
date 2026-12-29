import { FC, ReactNode, useEffect, useState } from "react";
import { ButtonItem, DialogButton, Focusable, PanelSection, PanelSectionRow, showModal, staticClasses } from "@decky/ui";
import { definePlugin, routerHook, toaster } from "@decky/api";
import { FaBell, FaCheck, FaChevronDown, FaChevronUp, FaCog, FaDiscord, FaHashtag, FaRegStar, FaServer, FaStar, FaVolumeUp } from "react-icons/fa";
import { getChannels, getGuilds, getSettings, getStatus, joinVoice, onNotification, onStatus, updateSettings } from "./api";
import { CallPanel } from "./components/CallCard";
import { ChannelModal } from "./components/ChannelModal";
import { SettingsModal } from "./components/SettingsModal";
import { VoiceOverlay } from "./components/VoiceOverlay";
import { VoicePanel } from "./components/VoicePanel";
import { watchControllers } from "./controllers";
import type { DeckyCordStatus, DiscordChannel, DiscordGuild } from "./types";

const OK = "#8fbb57";
const WARN = "#d9954f";
const BAD = "#ec5f6c";

const INITIAL: DeckyCordStatus = {
  state: "connecting",
  message: "Loading…",
  user: null,
  voice_settings: null,
  voice_channel: null,
  voice_connection: null,
  recent: [],
  call: null,
};

/** A button that opens and closes the list below it. */
const Group: FC<{ icon: ReactNode; label: string; children: ReactNode }> = ({ icon, label, children }) => {
  const [open, setOpen] = useState(false);
  return (
    <>
      <PanelSectionRow>
        <ButtonItem layout="below" icon={icon} onClick={() => setOpen(!open)}>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
            {label}
            {open ? <FaChevronUp size={11} /> : <FaChevronDown size={11} />}
          </span>
        </ButtonItem>
      </PanelSectionRow>
      {open && children}
    </>
  );
};

const openChannel = (id: string, name: string) => showModal(<ChannelModal channelId={id} channelName={name} />);

const join = async (channel: DiscordChannel) => {
  const res = await joinVoice(channel.id);
  if (!res.ok) toaster.toast({ title: "DeckyCord", body: res.error || "Could not join." });
};

const Content: FC = () => {
  const [status, setStatus] = useState<DeckyCordStatus>(INITIAL);
  const [guilds, setGuilds] = useState<DiscordGuild[]>([]);
  const [guildId, setGuildId] = useState<string | null>(null);
  const [channels, setChannels] = useState<DiscordChannel[]>([]);
  const [favorites, setFavorites] = useState<string[]>([]);
  const [listError, setListError] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [loading, setLoading] = useState(false);
  const connected = status.state === "connected";

  useEffect(() => {
    getStatus().then(setStatus);
    return onStatus(setStatus);
  }, []);

  useEffect(() => {
    if (!connected) return;
    let active = true;
    Promise.all([getGuilds(), getSettings()])
      .then(([res, settings]) => {
        if (!active) return;
        const list = res.guilds || [];
        setListError(res.ok ? null : res.error || "Could not load servers.");
        setFavorites(settings.favorite_guilds);
        setGuilds(list);
        setGuildId((list.find((g) => g.id === settings.current_guild) || list[0])?.id ?? null);
      })
      .catch((e) => active && setListError(String(e)));
    return () => {
      active = false;
    };
  }, [connected]);

  useEffect(() => {
    setChannels([]);
    if (!connected || !guildId) return;
    let active = true; // a slow answer for the previous server must not replace this one's
    updateSettings({ current_guild: guildId }).catch(() => {});
    setLoading(true);
    getChannels(guildId)
      .then((res) => {
        if (!active) return;
        setListError(res.ok ? null : res.error || "Could not load channels.");
        setChannels(res.channels || []);
      })
      .catch((e) => active && setListError(String(e)))
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, [connected, guildId]);

  const toggleFavorite = (id: string) => {
    const next = favorites.includes(id) ? favorites.filter((g) => g !== id) : [...favorites, id];
    setFavorites(next);
    updateSettings({ favorite_guilds: next }).catch(() => {});
  };

  const voiceChannels = channels.filter((c) => c.is_voice);
  const textChannels = channels.filter((c) => !c.is_voice);
  const note = listError || (loading ? "Loading channels…" : guilds.length ? null : "No servers.");

  return (
    <>
      {status.call && <CallPanel call={status.call} />}
      <PanelSection title="Connection">
        <PanelSectionRow>
          <div style={{ fontSize: "13px", padding: "4px 0", overflowWrap: "anywhere", color: connected ? OK : status.state === "error" ? BAD : WARN }}>
            {status.message}
            {connected && status.user && <div style={{ color: "#bdc3c7" }}>{status.user.global_name}</div>}
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" icon={<FaCog />} onClick={() => showModal(<SettingsModal status={status} />)}>
            {status.state === "setup" ? "Set up DeckyCord" : "Settings and audio"}
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      {connected && <VoicePanel status={status} />}

      {connected && (
        <PanelSection title="Servers">
          {guilds.length > 0 && (
            <PanelSectionRow>
              <ButtonItem layout="below" icon={<FaServer />} onClick={() => setPicking(!picking)}>
                <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
                  {guilds.find((g) => g.id === guildId)?.name || "Choose a server"}
                  {picking ? <FaChevronUp size={11} /> : <FaChevronDown size={11} />}
                </span>
              </ButtonItem>
            </PanelSectionRow>
          )}
          {picking &&
            guilds.map((g) => (
              <PanelSectionRow key={g.id}>
                <Focusable style={{ display: "flex", alignItems: "center", gap: "6px", padding: "2px 0" }} flow-children="horizontal">
                  <DialogButton
                    style={{ flex: 1, minWidth: 0, display: "flex", alignItems: "center", gap: "8px", padding: "8px 10px", textAlign: "left" }}
                    onClick={() => {
                      setGuildId(g.id);
                      setPicking(false);
                    }}
                  >
                    <span style={{ flexShrink: 0, display: "inline-flex" }}>{g.id === guildId ? <FaCheck color={OK} /> : <FaDiscord />}</span>
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{g.name}</span>
                  </DialogButton>
                  <DialogButton
                    style={{ flexShrink: 0, minWidth: "40px", width: "40px", padding: "8px 0", display: "flex", justifyContent: "center" }}
                    onClick={() => toggleFavorite(g.id)}
                  >
                    {favorites.includes(g.id) ? <FaStar color="#f2c21b" size={14} /> : <FaRegStar color="#bdc3c7" size={14} />}
                  </DialogButton>
                </Focusable>
              </PanelSectionRow>
            ))}
          {note && (
            <PanelSectionRow>
              <div style={{ fontSize: "12px", color: listError ? BAD : "#bdc3c7" }}>{note}</div>
            </PanelSectionRow>
          )}
          {voiceChannels.length > 0 && (
            <Group icon={<FaVolumeUp />} label={`Voice channels (${voiceChannels.length})`}>
              {voiceChannels.map((c) => {
                const here = status.voice_channel?.id === c.id;
                return (
                  <PanelSectionRow key={c.id}>
                    <ButtonItem layout="below" icon={<FaVolumeUp color={here ? OK : undefined} />} description={here ? "Connected" : undefined} onClick={() => join(c)}>
                      {c.name}
                    </ButtonItem>
                  </PanelSectionRow>
                );
              })}
            </Group>
          )}
          {textChannels.length > 0 && (
            <Group icon={<FaHashtag />} label={`Text channels (${textChannels.length})`}>
              {textChannels.map((c) => (
                <PanelSectionRow key={c.id}>
                  <ButtonItem layout="below" icon={<FaHashtag />} onClick={() => openChannel(c.id, c.name)}>
                    {c.name}
                  </ButtonItem>
                </PanelSectionRow>
              ))}
            </Group>
          )}
        </PanelSection>
      )}

      {connected && status.recent.length > 0 && (
        <PanelSection title="Recent messages">
          {status.recent.map((r) => (
            <PanelSectionRow key={r.id}>
              <ButtonItem layout="below" icon={<FaBell />} onClick={() => openChannel(r.id, r.name)}>
                {r.name}
              </ButtonItem>
            </PanelSectionRow>
          ))}
        </PanelSection>
      )}
    </>
  );
};

export default definePlugin(() => {
  // Registered for the plugin's lifetime, so toasts show even while the menu is closed
  const stop = onNotification((n) => toaster.toast({ title: n.title, body: n.body || "New message" }));
  const stopControllers = watchControllers();
  routerHook.addGlobalComponent("DeckyCordOverlay", VoiceOverlay);
  return {
    name: "DeckyCord",
    titleView: <div className={staticClasses.Title}>DeckyCord</div>,
    content: <Content />,
    icon: <FaDiscord />,
    onDismount() {
      stop();
      stopControllers();
      routerHook.removeGlobalComponent("DeckyCordOverlay");
    },
  };
});
