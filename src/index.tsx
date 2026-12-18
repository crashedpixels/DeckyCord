import { FC, useEffect, useMemo, useRef, useState } from "react";
import {
  ButtonItem,
  DialogButton,
  Focusable,
  PanelSection,
  PanelSectionRow,
  showModal,
  staticClasses,
} from "@decky/ui";
import { definePlugin, toaster } from "@decky/api";
import {
  FaCheck,
  FaChevronDown,
  FaChevronUp,
  FaCog,
  FaComments,
  FaDiscord,
  FaHashtag,
  FaRegStar,
  FaStar,
  FaServer,
  FaVolumeUp,
} from "react-icons/fa";
import {
  getChannels,
  getDmChannels,
  getGuilds,
  getSettings,
  getStatus,
  getVoiceParticipants,
  joinVoiceChannel,
  onDiscordMessage,
  onDiscordStatus,
  onGuildsUpdated,
  onChannelsUpdated,
  onVoiceStateUpdated,
  updateSettings,
} from "./api";
import { ChatModal } from "./components/ChatModal";
import { SettingsModal } from "./components/SettingsModal";
import { VoicePanel } from "./components/VoicePanel";
import type {
  DeckyCordSettings,
  DiscordChannel,
  DiscordGuild,
  DiscordStatus,
  VoiceParticipant,
} from "./types";

const DM_GUILD_ID = "__DM__";

const Content: FC = () => {
  const [status, setStatus] = useState<DiscordStatus>({
    connected: false,
    status: "Loading...",
    last_error: null,
    user: null,
    active_voice: {
      guild_id: null,
      channel_id: null,
      channel_name: null,
      self_mute: false,
      self_deaf: false,
    },
    companion_running: false,
  });

  const [showServerPicker, setShowServerPicker] = useState<boolean>(false);
  const [showVoiceChannels, setShowVoiceChannels] = useState<boolean>(false);
  const [showTextChannels, setShowTextChannels] = useState<boolean>(false);

  const [guilds, setGuilds] = useState<DiscordGuild[]>([]);
  const [selectedGuildId, setSelectedGuildId] = useState<string>(DM_GUILD_ID);
  const [channels, setChannels] = useState<DiscordChannel[]>([]);
  const [participants, setParticipants] = useState<VoiceParticipant[]>([]);
  const [notifyMessages, setNotifyMessages] = useState<boolean>(true);
  const [notifyCurrentServerOnly, setNotifyCurrentServerOnly] =
    useState<boolean>(false);
  const [notifyAlwaysDms, setNotifyAlwaysDms] = useState<boolean>(false);
  const [hasToken, setHasToken] = useState<boolean>(false);
  const [favoriteGuilds, setFavoriteGuilds] = useState<string[]>([]);
  const [serverListSnapshot, setServerListSnapshot] = useState<DiscordGuild[]>([]);

  const didAutoSelectGuildRef = useRef<boolean>(false);
  const selectedGuildIdRef = useRef<string>(selectedGuildId);
  selectedGuildIdRef.current = selectedGuildId;

  const applySettings = (cfg: DeckyCordSettings) => {
    setHasToken(Boolean(cfg.has_token));
    setFavoriteGuilds(Array.isArray(cfg.favorite_guilds) ? cfg.favorite_guilds : []);
    setNotifyMessages(cfg.notify_messages ?? true);
    setNotifyCurrentServerOnly(Boolean(cfg.notify_current_server_only));
    setNotifyAlwaysDms(Boolean(cfg.notify_always_dms));
  };

  const openSettingsModal = () => {
    showModal(
      <SettingsModal
        companionRunning={Boolean(status.companion_running)}
        onSettingsChanged={(cfg) => {
          applySettings(cfg);
          refreshAll();
        }}
      />
    );
  };

  const refreshAll = async () => {
    try {
      const [st, cfg, gList] = await Promise.all([
        getStatus(),
        getSettings(),
        getGuilds(),
      ]);
      setStatus(st);
      applySettings(cfg);
      setGuilds(gList);
      if (!didAutoSelectGuildRef.current && gList.length > 0) {
        didAutoSelectGuildRef.current = true;
        setSelectedGuildId(gList[0].id);
      }

    } catch (err) {
      toaster.toast({ title: "DeckyCord", body: `Init error: ${String(err)}` });
    }
  };

  useEffect(() => {
    refreshAll();

    const unsubStatus = onDiscordStatus((next) => setStatus(next));
    const unsubGuilds = onGuildsUpdated((list) => {
      setGuilds(list);
      if (!didAutoSelectGuildRef.current && list.length > 0) {
        didAutoSelectGuildRef.current = true;
        setSelectedGuildId(list[0].id);
      }
    });
    const unsubVoice = onVoiceStateUpdated((payload) => {
      if (payload.guild_id === selectedGuildIdRef.current) {
        setParticipants(payload.participants);
      }
    });

    const unsubChannels = onChannelsUpdated((ev) => {
      if (ev.guild_id === selectedGuildIdRef.current) {
        getChannels(ev.guild_id)
          .then((list) => setChannels(list || []))
          .catch(() => {});
      }
    });

    return () => {
      unsubStatus();
      unsubGuilds();
      unsubVoice();
      unsubChannels();
    };
  }, []);

  useEffect(() => {
    const unsubMsg = onDiscordMessage((msg) => {
      if (!notifyMessages) return;
      if (msg.author_id === status.user?.id) return;
      const isDm = msg.guild_id === null || msg.guild_id === undefined;
      if (notifyCurrentServerOnly) {
        if (isDm) {
          if (!notifyAlwaysDms && selectedGuildId !== DM_GUILD_ID) return;
        } else if (msg.guild_id !== selectedGuildId) {
          return;
        }
      }
      toaster.toast({
        title: `Discord • ${msg.author_name}`,
        body: msg.content || "[Attachment]",
      });
    });
    return () => unsubMsg();
  }, [notifyMessages, notifyCurrentServerOnly, notifyAlwaysDms, selectedGuildId, status.user?.id]);

  useEffect(() => {
    if (!status.connected) {
      setChannels([]);
      setParticipants([]);
      return;
    }
    if (selectedGuildId === DM_GUILD_ID) {
      getDmChannels()
        .then((list) => setChannels(list || []))
        .catch(() => setChannels([]));
      setParticipants([]);
    } else {
      getChannels(selectedGuildId)
        .then((list) => setChannels(list || []))
        .catch(() => setChannels([]));
      getVoiceParticipants(selectedGuildId)
        .then((list) => setParticipants(list || []))
        .catch(() => setParticipants([]));
    }
  }, [selectedGuildId, status.connected]);

  const currentGuildName = useMemo(() => {
    if (selectedGuildId === DM_GUILD_ID) return "Direct Messages";
    return guilds.find((g) => g.id === selectedGuildId)?.name || "Server";
  }, [guilds, selectedGuildId]);

  const textChannels = useMemo(
    () =>
      channels.filter(
        (c) => c.type === 0 || c.type === 1 || c.type === 3 || c.type === 5
      ),
    [channels]
  );

  const voiceChannels = useMemo(
    () => channels.filter((c) => c.type === 2 || c.type === 13),
    [channels]
  );

  const openChat = (channel: DiscordChannel) => {
    showModal(<ChatModal channel={channel} guildName={currentGuildName} />);
  };

  const handleJoinVoice = async (channel: DiscordChannel) => {
    if (!channel.guild_id) return;
    const res = await joinVoiceChannel(
      channel.guild_id,
      channel.id,
      channel.name
    );
    if (!res.ok) {
      toaster.toast({
        title: "DeckyCord",
        body: res.error || "Failed to join voice channel.",
      });
    }
  };

  const sortGuildsByFavorite = (list: DiscordGuild[], favIds: string[]) => {
    const favSet = new Set(favIds);
    const favs = list.filter((g) => favSet.has(g.id));
    const rest = list.filter((g) => !favSet.has(g.id));
    return [...favs, ...rest];
  };

  const toggleServerPicker = () => {
    if (!showServerPicker) {
      setServerListSnapshot(sortGuildsByFavorite(guilds, favoriteGuilds));
      setShowServerPicker(true);
    } else {
      setShowServerPicker(false);
    }
  };

  const toggleFavoriteGuild = async (guildId: string) => {
    const nextFavs = favoriteGuilds.includes(guildId)
      ? favoriteGuilds.filter((id) => id !== guildId)
      : [...favoriteGuilds, guildId];
    setFavoriteGuilds(nextFavs);
    try {
      await updateSettings({ favorite_guilds: nextFavs });
    } catch {
      // Ignore transient error
    }
  };

  const selectServer = (id: string) => {
    didAutoSelectGuildRef.current = true;
    setSelectedGuildId(id);
    setShowServerPicker(false);
  };

  return (
    <>
      <PanelSection title="Connection">
        <PanelSectionRow>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              fontSize: "13px",
              padding: "4px 0",
            }}
          >
            <span>
              Status:{" "}
              <strong style={{ color: status.connected ? "#4ade80" : "#f87171" }}>
                {status.status}
              </strong>
            </span>
            {status.user && (
              <span style={{ color: "#9ba3b0" }}>
                {status.user.global_name}
              </span>
            )}
          </div>
        </PanelSectionRow>

        {status.last_error && (
          <PanelSectionRow>
            <div style={{ fontSize: "12px", color: "#f87171", wordBreak: "break-word" }}>
              {status.last_error}
            </div>
          </PanelSectionRow>
        )}

        {!hasToken && (
          <PanelSectionRow>
            <div style={{ fontSize: "12px", color: "#fbbf24", padding: "2px 0" }}>
              Click here to log in
            </div>
          </PanelSectionRow>
        )}

        <PanelSectionRow>
          <ButtonItem
            layout="below"
            icon={<FaCog />}
            description="Account, Mic/Output & Notifications"
            onClick={openSettingsModal}
          >
            Settings & Audio
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      <VoicePanel
        activeVoice={status.active_voice}
        participants={participants}
      />

      {status.connected && (
        <>
          <PanelSection title="Server / DMs">
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                icon={<FaServer />}
                description="Tap to switch server or Direct Messages"
                onClick={toggleServerPicker}
              >
                <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
                  {currentGuildName}
                  {showServerPicker ? (
                    <FaChevronUp size={11} />
                  ) : (
                    <FaChevronDown size={11} />
                  )}
                </span>
              </ButtonItem>
            </PanelSectionRow>

            {showServerPicker && (
              <>
                <PanelSectionRow>
                  <ButtonItem
                    layout="below"
                    icon={
                      selectedGuildId === DM_GUILD_ID ? (
                        <FaCheck color="#4ade80" />
                      ) : (
                        <FaComments />
                      )
                    }
                    onClick={() => selectServer(DM_GUILD_ID)}
                  >
                    Direct Messages
                  </ButtonItem>
                </PanelSectionRow>
                {(serverListSnapshot.length > 0 ? serverListSnapshot : guilds).map((g) => {
                  const isFav = favoriteGuilds.includes(g.id);
                  const isSelected = selectedGuildId === g.id;
                  return (
                    <PanelSectionRow key={g.id}>
                      <Focusable
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: "6px",
                          width: "100%",
                          padding: "2px 0",
                        }}
                      >
                        <DialogButton
                          style={{
                            flex: 1,
                            minWidth: 0,
                            display: "flex",
                            alignItems: "center",
                            gap: "8px",
                            padding: "8px 10px",
                            textAlign: "left",
                            overflow: "hidden",
                          }}
                          onClick={() => selectServer(g.id)}
                        >
                          <span style={{ flexShrink: 0, display: "inline-flex" }}>
                            {isSelected ? (
                              <FaCheck color="#4ade80" />
                            ) : (
                              <FaDiscord />
                            )}
                          </span>
                          <span
                            style={{
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap",
                            }}
                          >
                            {g.name}
                          </span>
                        </DialogButton>
                        <DialogButton
                          style={{
                            flexShrink: 0,
                            minWidth: "40px",
                            width: "40px",
                            padding: "8px 0",
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "center",
                          }}
                          onClick={() => toggleFavoriteGuild(g.id)}
                        >
                          {isFav ? (
                            <FaStar color="#fbbf24" size={14} />
                          ) : (
                            <FaRegStar color="#9ba3b0" size={14} />
                          )}
                        </DialogButton>
                      </Focusable>
                    </PanelSectionRow>
                  );
                })}
              </>
            )}
          </PanelSection>

          {voiceChannels.length > 0 && (
            <PanelSection>
              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  icon={<FaVolumeUp />}
                  onClick={() => setShowVoiceChannels((prev) => !prev)}
                >
                  <span
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      width: "100%",
                      gap: "6px",
                    }}
                  >
                    <span>Voice Channels ({voiceChannels.length})</span>
                    {showVoiceChannels ? (
                      <FaChevronUp size={11} />
                    ) : (
                      <FaChevronDown size={11} />
                    )}
                  </span>
                </ButtonItem>
              </PanelSectionRow>

              {showVoiceChannels &&
                voiceChannels.map((ch) => {
                  const count = participants.filter(
                    (p) => p.channel_id === ch.id
                  ).length;
                  const isActive = status.active_voice.channel_id === ch.id;
                  return (
                    <PanelSectionRow key={ch.id}>
                      <ButtonItem
                        layout="below"
                        icon={<FaVolumeUp color={isActive ? "#4ade80" : undefined} />}
                        description={
                          isActive
                            ? "Connected"
                            : count > 0
                            ? `${count} in voice`
                            : undefined
                        }
                        onClick={() => handleJoinVoice(ch)}
                      >
                        {ch.name}
                      </ButtonItem>
                    </PanelSectionRow>
                  );
                })}
            </PanelSection>
          )}

          <PanelSection>
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                icon={
                  selectedGuildId === DM_GUILD_ID ? (
                    <FaComments />
                  ) : (
                    <FaHashtag />
                  )
                }
                onClick={() => setShowTextChannels((prev) => !prev)}
              >
                <span
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    width: "100%",
                    gap: "6px",
                  }}
                >
                  <span>
                    {selectedGuildId === DM_GUILD_ID
                      ? `Direct Messages (${textChannels.length})`
                      : `Text Channels (${textChannels.length})`}
                  </span>
                  {showTextChannels ? (
                    <FaChevronUp size={11} />
                  ) : (
                    <FaChevronDown size={11} />
                  )}
                </span>
              </ButtonItem>
            </PanelSectionRow>

            {showTextChannels &&
              (textChannels.length === 0 ? (
                <PanelSectionRow>
                  <div style={{ fontSize: "12px", color: "#9ba3b0" }}>
                    No accessible{" "}
                    {selectedGuildId === DM_GUILD_ID
                      ? "direct messages."
                      : "text channels."}
                  </div>
                </PanelSectionRow>
              ) : (
                textChannels.map((ch) => (
                  <PanelSectionRow key={ch.id}>
                    <ButtonItem
                      layout="below"
                      icon={
                        selectedGuildId === DM_GUILD_ID ? (
                          <FaComments />
                        ) : (
                          <FaHashtag />
                        )
                      }
                      onClick={() => openChat(ch)}
                    >
                      {ch.name}
                    </ButtonItem>
                  </PanelSectionRow>
                ))
              ))}
          </PanelSection>
        </>
      )}
    </>
  );
};

export default definePlugin(() => {
  return {
    name: "DeckyCord",
    titleView: <div className={staticClasses.Title}>DeckyCord</div>,
    content: <Content />,
    icon: <FaDiscord />,
    onDismount() {},
  };
});
