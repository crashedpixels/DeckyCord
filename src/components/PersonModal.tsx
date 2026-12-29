import { FC, useState } from "react";
import { DialogButton, Focusable, ModalRoot, SliderField, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { setUserVoice } from "../api";
import type { VoiceParticipant } from "../types";

/** How loud one person is for you. */
export const PersonModal: FC<{ person: VoiceParticipant; closeModal?: () => void }> = ({ person, closeModal }) => {
  const [volume, setVolume] = useState(Math.round(person.volume));
  const [muted, setMuted] = useState(person.local_mute);
  const change = async (changes: { volume?: number; mute?: boolean }) => {
    const res = await setUserVoice(person.user_id, changes);
    if (!res.ok) toaster.toast({ title: "DeckyCord", body: res.error || "Discord did not accept that." });
  };
  return (
    <ModalRoot onCancel={closeModal} closeModal={closeModal}>
      <div style={{ fontWeight: "bold", fontSize: "18px", marginBottom: "8px" }}>{person.username}</div>
      <SliderField
        label="Volume"
        description="Only for you. Discord keeps it for the next call too."
        value={volume}
        min={0}
        max={200}
        step={5}
        valueSuffix="%"
        showValue
        disabled={muted}
        onChange={(v) => { setVolume(v); void change({ volume: v }); }}
      />
      <ToggleField label="Mute for me" checked={muted} onChange={(on) => { setMuted(on); void change({ mute: on }); }} />
      <Focusable style={{ marginTop: "10px" }}>
        <DialogButton onClick={closeModal}>Close</DialogButton>
      </Focusable>
    </ModalRoot>
  );
};
