import { FC } from "react";
import { ButtonItem, DialogButton, PanelSection, PanelSectionRow, showModal } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaHeadphones, FaMicrophone, FaMicrophoneSlash, FaPhoneSlash, FaVolumeMute } from "react-icons/fa";
import { leaveVoice, setVoiceSettings } from "../api";
import type { DeckyCordStatus, Result, VoiceParticipant } from "../types";
import { PersonModal } from "./PersonModal";

const OK = "#8fbb57";
const BAD = "#ec5f6c";

const report = (res: Result) => {
  if (!res.ok) toaster.toast({ title: "DeckyCord", body: res.error || "Discord did not accept that." });
};

/** Someone in the call. Press one of the others to change how loud they are for you. */
const Person: FC<{ person: VoiceParticipant; me: boolean }> = ({ person: p, me }) => {
  const row = (
    <>
      <span style={{ width: 8, height: 8, borderRadius: 4, flexShrink: 0, background: p.speaking ? OK : "#3b4045" }} />
      <span style={{ flexGrow: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.username}</span>
      {!me && !p.local_mute && Math.round(p.volume) !== 100 && <span>{Math.round(p.volume)}%</span>}
      {!me && p.local_mute && <span style={{ color: BAD }}>muted for you</span>}
      {(p.self_mute || p.mute) && <FaMicrophoneSlash color={BAD} size={11} />}
      {(p.self_deaf || p.deaf) && <FaVolumeMute color={BAD} size={11} />}
    </>
  );
  const style = { display: "flex", alignItems: "center", gap: "6px", padding: "4px 2px" };
  if (me) return <div style={style}>{row}</div>;
  return (
    <DialogButton
      onClick={() => showModal(<PersonModal person={p} />)}
      style={{ ...style, minWidth: 0, width: "100%", height: "auto", minHeight: 0, fontSize: "12px", lineHeight: "18px", textAlign: "left" }}
    >
      {row}
    </DialogButton>
  );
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
              <Person key={p.user_id} person={p} me={p.user_id === status.user?.id} />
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
