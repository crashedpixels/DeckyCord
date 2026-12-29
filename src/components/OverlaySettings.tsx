import { FC, useEffect, useState } from "react";
import { DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { getSettings, updateSettings } from "../api";
import { canShowOverGames, lastTimeInGame } from "../composition";
import type { DeckyCordSettings, OverlayPosition } from "../types";

const POSITIONS: { data: OverlayPosition; label: string }[] = [
  { data: "top-left", label: "Top left" },
  { data: "top-right", label: "Top right" },
  { data: "bottom-left", label: "Bottom left" },
  { data: "bottom-right", label: "Bottom right" },
];

export const OverlaySettings: FC = () => {
  const [settings, setSettings] = useState<DeckyCordSettings | null>(null);
  useEffect(() => {
    getSettings().then(setSettings).catch(() => {});
  }, []);
  if (!settings) return null;
  const save = (patch: Partial<DeckyCordSettings>) => {
    setSettings((now) => now && { ...now, ...patch });
    updateSettings(patch).catch(() => {});
  };
  const off = !settings.overlay_enabled;

  return (
    <>
        <ToggleField
          label="Show who's in the call"
          description={
            canShowOverGames()
              ? "In a corner of the screen while you're in a voice channel, also over games"
              : "This version of Steam doesn't let DeckyCord draw over games, so it only shows in Steam itself"
          }
          checked={settings.overlay_enabled}
          onChange={(val) => save({ overlay_enabled: val })}
        />
        <DropdownItem
          label="Corner"
          rgOptions={POSITIONS}
          selectedOption={settings.overlay_position}
          disabled={off}
          onChange={(option) => save({ overlay_position: option.data })}
        />
        <SliderField label="Size" value={settings.overlay_size} min={60} max={200} step={10} valueSuffix="%" showValue disabled={off} onChange={(val) => save({ overlay_size: val })} />
        <SliderField label="Opacity" value={settings.overlay_opacity} min={20} max={100} step={10} valueSuffix="%" showValue disabled={off} onChange={(val) => save({ overlay_opacity: val })} />
        <ToggleField label="Names" checked={settings.overlay_names} disabled={off} onChange={(val) => save({ overlay_names: val })} />
        <ToggleField
          label="Only whoever is talking"
          description="Everyone else stays hidden until they speak"
          checked={settings.overlay_speaking_only}
          disabled={off}
          onChange={(val) => save({ overlay_speaking_only: val })}
        />
        <Field label="Last time in a game" description={lastTimeInGame() ?? "Not seen yet. Be in a call, play for about 10 seconds with Steam's menus closed, then look here again."} focusable />
    </>
  );
};
