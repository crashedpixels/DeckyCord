import { findModuleExport } from "@decky/ui";

// Steam only draws its interface over a running game while something asks for it. Its own notifications do so
// with this hook, which has no public name, so it is recognised by what it calls. "Notification" lets the game
// keep the buttons and the touchscreen.
const NOTIFICATION = 1;
type CompositionHook = (composition: number, reason: string) => unknown;

const isHook = (candidate: unknown): boolean => {
  if (typeof candidate !== "function") return false;
  const source = candidate.toString();
  return (
    ["AddMinimumCompositionStateRequest", "ChangeMinimumCompositionStateRequest", "RemoveMinimumCompositionStateRequest"].every(
      (name) => source.includes(name)
    ) && !source.includes("m_mapCompositionStateRequests")
  );
};

const found: CompositionHook | undefined = findModuleExport(isHook);
if (!found) console.warn("[DeckyCord] Steam changed: the overlay can't be shown over games");

export const canShowOverGames = Boolean(found);
export const useShowOverGame: () => void = found ? () => void found(NOTIFICATION, "DeckyCord") : () => {};
