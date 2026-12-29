import { ReactNode, useEffect, useState } from "react";

// Which controllers Steam sees, to show the buttons as they are printed on them. The numbers are Steam's EControllerType.
interface Pad {
  nControllerIndex: number;
  eControllerType: number;
  bNintendoLayout?: boolean;
}
const BUILT_IN = 4; // the Steam Deck's own
const PS4 = 34;
const PS5 = [45, 48];
const VIEW_SYMBOL = [BUILT_IN, 32, 46]; // Steam Deck, Xbox One and later, Xbox Elite
const SWITCH = [38, 39, 40, 41, 42, 44];

let pads: Pad[] = [];
const watchers = new Set<() => void>();

/** Follows the list of controllers for as long as the plugin runs. Returns what stops it. */
export function watchControllers(): () => void {
  try {
    const listener = (window as any).SteamClient.Input.RegisterForControllerListChanges((list: Pad[]) => {
      pads = Array.isArray(list) ? list : [];
      watchers.forEach((tell) => tell());
    });
    return () => listener?.unregister?.();
  } catch {
    return () => {}; // the buttons are called Select, A and B then
  }
}

const svg = { width: "1.1em", height: "1.1em", viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", strokeWidth: 1.6, style: { verticalAlign: "-0.2em" } };
const ViewIcon = <svg {...svg}><rect x="1.5" y="1.5" width="9" height="9" rx="1" /><path d="M13 5.5h.5a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1V13" /></svg>;
const CreateIcon = <svg {...svg} strokeLinecap="round"><path d="M8 2v7M3 4l2.5 5.5M13 4l-2.5 5.5" /></svg>;
const MinusIcon = <svg {...svg} strokeWidth={2.4} strokeLinecap="round"><path d="M3 8h10" /></svg>;
const CrossIcon = <svg {...svg} strokeLinecap="round"><path d="M3 3l10 10M13 3L3 13" /></svg>;
const CircleIcon = <svg {...svg}><circle cx="8" cy="8" r="5.8" /></svg>;

export interface Buttons {
  select: ReactNode;
  a: ReactNode;
  b: ReactNode;
}

function buttonsOf(pad?: Pad): Buttons {
  const type = pad?.eControllerType ?? 0;
  if (type === PS4) return { select: "Share", a: CrossIcon, b: CircleIcon };
  if (PS5.includes(type)) return { select: CreateIcon, a: CrossIcon, b: CircleIcon };
  // Steam goes by position unless told to use Nintendo's layout, and Nintendo prints A and B the other way around
  if (SWITCH.includes(type)) return pad?.bNintendoLayout ? { select: MinusIcon, a: "A", b: "B" } : { select: MinusIcon, a: "B", b: "A" };
  return { select: VIEW_SYMBOL.includes(type) ? ViewIcon : "Select", a: "A", b: "B" };
}

/** The buttons of the controller with this index. Without one, of a connected controller before the Deck's own. */
export function useButtons(index?: number): Buttons {
  const [, redraw] = useState(0);
  useEffect(() => {
    const tell = () => redraw((n) => n + 1);
    watchers.add(tell);
    tell();
    return () => void watchers.delete(tell);
  }, []);
  return buttonsOf(pads.find((p) => p.nControllerIndex === index) ?? pads.find((p) => p.eControllerType !== BUILT_IN) ?? pads[0]);
}
