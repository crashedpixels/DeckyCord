import { FC } from "react";
import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { toaster } from "@decky/api";
import {
  FaHeadphones,
  FaMicrophone,
  FaMicrophoneSlash,
  FaPhoneSlash,
  FaVolumeMute,
} from "react-icons/fa";
import { joinVoiceChannel, leaveVoiceChannel, setVoiceState } from "../api";
import type { ActiveVoiceState, VoiceParticipant } from "../types";

interface VoicePanelProps {
  activeVoice: ActiveVoiceState;
  participants: VoiceParticipant[];
  companionRunning: boolean; // the Discord app on this device, which may be the one in the call
}

export const VoicePanel: FC<VoicePanelProps> = ({
  activeVoice,
  participants,
  companionRunning,
}) => {
  const inVoice = Boolean(activeVoice.channel_id);

  const channelParticipants = inVoice
    ? participants.filter((p) => p.channel_id === activeVoice.channel_id)
    : [];

  const toggleMute = async () => {
    await setVoiceState(!activeVoice.self_mute, activeVoice.self_deaf);
  };

  const toggleDeaf = async () => {
    const nextDeaf = !activeVoice.self_deaf;
    await setVoiceState(nextDeaf ? true : activeVoice.self_mute, nextDeaf);
  };

  const handleLeave = async () => {
    await leaveVoiceChannel();
    toaster.toast({
      title: "DeckyCord",
      body: "Disconnected from voice channel.",
    });
  };

  const moveHere = async () => {
    if (activeVoice.guild_id && activeVoice.channel_id) {
      await joinVoiceChannel(activeVoice.guild_id, activeVoice.channel_id, activeVoice.channel_name || "");
    }
  };

  if (!inVoice) {
    return null;
  }

  if (activeVoice.elsewhere && !companionRunning) {
    return (
      <PanelSection title="Voice on Another Device">
        <PanelSectionRow>
          <div style={{ fontSize: "13px", fontWeight: 700, color: "#60a5fa" }}>
            {activeVoice.channel_name || activeVoice.channel_id}
          </div>
          <div style={{ fontSize: "12px", color: "#cbd5e1", marginTop: "4px" }}>
            {activeVoice.self_deaf ? "Deafened" : activeVoice.self_mute ? "Muted" : "Mic on"}
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={moveHere} icon={<FaHeadphones color="#60a5fa" />}>
            Move Call Here
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
    );
  }

  return (
    <PanelSection title="Active Voice">
      <PanelSectionRow>
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: "4px",
            padding: "4px 0",
          }}
        >
          <div style={{ fontSize: "13px", fontWeight: 700, color: "#4ade80" }}>
            Connected: {activeVoice.channel_name || activeVoice.channel_id}
          </div>
          {channelParticipants.length > 0 ? (
            <div style={{ fontSize: "12px", color: "#cbd5e1", marginTop: "4px" }}>
              {channelParticipants.map((p) => (
                <div
                  key={p.user_id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "6px",
                    padding: "2px 0",
                  }}
                >
                  <span>• {p.username}</span>
                  {(p.self_mute || p.mute) && (
                    <FaMicrophoneSlash color="#f87171" size={11} />
                  )}
                  {(p.self_deaf || p.deaf) && (
                    <FaVolumeMute color="#f87171" size={11} />
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div style={{ fontSize: "11px", color: "#9ba3b0" }}>
              No other participants visible.
            </div>
          )}
        </div>
      </PanelSectionRow>

      <PanelSectionRow>
        <ButtonItem
          layout="below"
          onClick={toggleMute}
          icon={
            activeVoice.self_mute ? (
              <FaMicrophoneSlash color="#f87171" />
            ) : (
              <FaMicrophone color="#4ade80" />
            )
          }
        >
          {activeVoice.self_mute ? "Unmute Mic" : "Mute Mic"}
        </ButtonItem>
      </PanelSectionRow>

      <PanelSectionRow>
        <ButtonItem
          layout="below"
          onClick={toggleDeaf}
          icon={
            activeVoice.self_deaf ? (
              <FaVolumeMute color="#f87171" />
            ) : (
              <FaHeadphones color="#60a5fa" />
            )
          }
        >
          {activeVoice.self_deaf ? "Undeafen" : "Deafen"}
        </ButtonItem>
      </PanelSectionRow>

      <PanelSectionRow>
        <ButtonItem
          layout="below"
          onClick={handleLeave}
          icon={<FaPhoneSlash color="#ef4444" />}
        >
          Leave Voice Channel
        </ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
};
