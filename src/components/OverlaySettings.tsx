import { FC, useEffect, useState } from "react";
import { DropdownItem, PanelSectionRow, SliderField, ToggleField } from "@decky/ui";
import { getSettings, updateSettings } from "../api";
import { canShowOverGames } from "../composition";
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
      <PanelSectionRow>
        <ToggleField
          label="Show Who's in the Call"
          description={
            canShowOverGames
              ? "In a corner of the screen while you're in a voice channel, also over games"
              : "This version of Steam doesn't let DeckyCord draw over games, so it only shows in Steam itself"
          }
          checked={settings.overlay_enabled}
          onChange={(val) => save({ overlay_enabled: val })}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <DropdownItem
          label="Corner"
          rgOptions={POSITIONS}
          selectedOption={settings.overlay_position}
          disabled={off}
          onChange={(option) => save({ overlay_position: option.data })}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <SliderField label="Size" value={settings.overlay_size} min={60} max={200} step={10} valueSuffix="%" showValue disabled={off} onChange={(val) => save({ overlay_size: val })} />
      </PanelSectionRow>
      <PanelSectionRow>
        <SliderField label="Opacity" value={settings.overlay_opacity} min={20} max={100} step={10} valueSuffix="%" showValue disabled={off} onChange={(val) => save({ overlay_opacity: val })} />
      </PanelSectionRow>
      <PanelSectionRow>
        <ToggleField label="Names" checked={settings.overlay_names} disabled={off} onChange={(val) => save({ overlay_names: val })} />
      </PanelSectionRow>
      <PanelSectionRow>
        <ToggleField
          label="Only Whoever Is Talking"
          description="DeckyCord only knows who's talking when it carries the call itself. Otherwise everyone shows."
          checked={settings.overlay_speaking_only}
          disabled={off}
          onChange={(val) => save({ overlay_speaking_only: val })}
        />
      </PanelSectionRow>
    </>
  );
};
