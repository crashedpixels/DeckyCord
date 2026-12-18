import { FC } from "react";
import { ButtonItem, PanelSection, PanelSectionRow, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaMicrophoneSlash, FaPhoneSlash, FaVolumeMute } from "react-icons/fa";
import { leaveVoice, setVoiceSettings } from "../api";
import type { DeckyCordStatus } from "../types";

const report = (res: { ok: boolean; error?: string }) => {
  if (!res.ok) toaster.toast({ title: "DeckyCord", body: res.error || "Discord did not accept that." });
};

export const VoicePanel: FC<{ status: DeckyCordStatus }> = ({ status }) => {
  const vs = status.voice_settings;
  const vc = status.voice_channel;
  return (
    <PanelSection title={vc ? `Voice: ${vc.name}` : "Voice"}>
      {vc && (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", lineHeight: "20px" }}>
            {status.voice_connection && status.voice_connection !== "VOICE_CONNECTED" && (
              <div style={{ opacity: 0.7 }}>{status.voice_connection.replace(/_/g, " ").toLowerCase()}</div>
            )}
            {vc.participants.length === 0 && <div style={{ opacity: 0.7 }}>No one else here</div>}
            {vc.participants.map((p) => (
              <div key={p.user_id} style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                <span
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: 4,
                    background: p.speaking ? "#3ba55d" : "#4f545c",
                    flexShrink: 0,
                  }}
                />
                <span style={{ flexGrow: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {p.username}
                </span>
                {(p.self_mute || p.mute) && <FaMicrophoneSlash size={11} />}
                {(p.self_deaf || p.deaf) && <FaVolumeMute size={11} />}
              </div>
            ))}
          </div>
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        <ToggleField
          label="Mute microphone"
          checked={Boolean(vs?.mute)}
          disabled={!vs}
          onChange={async (v) => report(await setVoiceSettings({ mute: v }))}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <ToggleField
          label="Deafen"
          checked={Boolean(vs?.deaf)}
          disabled={!vs}
          onChange={async (v) => report(await setVoiceSettings({ deaf: v }))}
        />
      </PanelSectionRow>
      {vc && (
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={async () => report(await leaveVoice())}>
            <FaPhoneSlash style={{ marginRight: 8 }} />
            Leave voice channel
          </ButtonItem>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
};
