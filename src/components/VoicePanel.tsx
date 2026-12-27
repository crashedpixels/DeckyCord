import { FC } from "react";
import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaHeadphones, FaMicrophone, FaMicrophoneSlash, FaPhoneSlash, FaVolumeMute } from "react-icons/fa";
import { leaveVoice, setVoiceSettings } from "../api";
import type { DeckyCordStatus, Result } from "../types";

const OK = "#8fbb57";
const BAD = "#ec5f6c";

const report = (res: Result) => {
  if (!res.ok) toaster.toast({ title: "DeckyCord", body: res.error || "Discord did not accept that." });
};

/** Mute and deafen, and who is in the call. These are the Discord app's own settings, so they work outside a call too. */
export const VoicePanel: FC<{ status: DeckyCordStatus }> = ({ status }) => {
  const { voice_settings: vs, voice_channel: vc, voice_connection: link } = status;
  // Undeafening or unmuting while deafened turns both off, as it does in Discord
  const muted = Boolean(vs?.mute || vs?.deaf);
  return (
    <PanelSection title="Voice">
      {vc && (
        <PanelSectionRow>
          <div style={{ padding: "4px 0", fontSize: "12px", color: "#bdc3c7" }}>
            <div style={{ fontSize: "13px", fontWeight: 700, color: OK, marginBottom: "4px" }}>{vc.name}</div>
            {link && link !== "VOICE_CONNECTED" && <div>{link.replace(/_/g, " ").toLowerCase()}</div>}
            {vc.participants.map((p) => (
              <div key={p.user_id} style={{ display: "flex", alignItems: "center", gap: "6px", padding: "2px 0" }}>
                <span style={{ width: 8, height: 8, borderRadius: 4, flexShrink: 0, background: p.speaking ? OK : "#3b4045" }} />
                <span style={{ flexGrow: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.username}</span>
                {(p.self_mute || p.mute) && <FaMicrophoneSlash color={BAD} size={11} />}
                {(p.self_deaf || p.deaf) && <FaVolumeMute color={BAD} size={11} />}
              </div>
            ))}
          </div>
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        <ButtonItem
          layout="below"
          disabled={!vs}
          icon={muted ? <FaMicrophoneSlash color={BAD} /> : <FaMicrophone color={OK} />}
          onClick={async () => report(await setVoiceSettings(vs?.deaf ? { mute: false, deaf: false } : { mute: !vs?.mute }))}
        >
          {muted ? "Unmute mic" : "Mute mic"}
        </ButtonItem>
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem
          layout="below"
          disabled={!vs}
          icon={vs?.deaf ? <FaVolumeMute color={BAD} /> : <FaHeadphones />}
          onClick={async () => report(await setVoiceSettings({ deaf: !vs?.deaf }))}
        >
          {vs?.deaf ? "Undeafen" : "Deafen"}
        </ButtonItem>
      </PanelSectionRow>
      {vc && (
        <PanelSectionRow>
          <ButtonItem layout="below" icon={<FaPhoneSlash color={BAD} />} onClick={async () => report(await leaveVoice())}>
            Leave voice channel
          </ButtonItem>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
};
