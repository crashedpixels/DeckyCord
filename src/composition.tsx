import { findModuleExport } from "@decky/ui";
import { FC, useEffect, useRef, useState } from "react";

// Steam only draws its interface over a running game while something asks for it, as its own notifications do.
// "Notification" lets the game keep the buttons and the touchscreen.
const NOTIFICATION = 1;
const NAME = "DeckyCord";

interface CompositionStore {
  AddMinimumCompositionStateRequest(composition: number, name: string): void;
  RemoveMinimumCompositionStateRequest(composition: number, name: string): void;
  GetCompositionState?(): number | null;
}
interface SteamWindow {
  BrowserWindow?: Window;
  CompositionStateStore?: CompositionStore;
  MainRunningAppID?: number;
  MenuStore?: { GetOpenSideMenu?(): number };
  IsGamepadUIOverlayWindow?(): boolean;
}

const attempt = <T,>(what: () => T): T | undefined => {
  try {
    return what();
  } catch {
    return undefined;
  }
};
const windowStore = () => attempt(() => (window as any).SteamUIStore?.WindowStore);
const mainWindow = (): SteamWindow | undefined => attempt(() => windowStore()?.GamepadUIMainWindowInstance);
const canAsk = (win?: SteamWindow): boolean =>
  typeof win?.CompositionStateStore?.AddMinimumCompositionStateRequest === "function" &&
  typeof win.CompositionStateStore.RemoveMinimumCompositionStateRequest === "function";

/** Steam's object for a window. In Gaming Mode the main window is over the game; in Big Picture on the desktop each game
 *  has an overlay window of its own. Decky draws plugins in all of them, and each has to ask for itself. */
const steamWindowOf = (view: Window | null | undefined): SteamWindow | undefined =>
  attempt(() => {
    const all: SteamWindow[] = [mainWindow(), ...(windowStore()?.SteamUIWindows ?? []), ...(windowStore()?.OverlayWindows ?? [])];
    return view ? all.find((w) => w?.BrowserWindow === view && canAsk(w)) : undefined;
  });

// The hook that Steam's notifications use, for a Steam without the above. It has no public name, so it is recognised
// by what it calls. Newer versions of Steam hide it from plugins.
type CompositionHook = (composition: number, name: string) => unknown;
let hook: CompositionHook | undefined;
const findHook = (): CompositionHook | undefined =>
  (hook ??= attempt(() =>
    findModuleExport((candidate: unknown) => {
      if (typeof candidate !== "function") return false;
      const source = candidate.toString();
      return (
        ["AddMinimumCompositionStateRequest", "ChangeMinimumCompositionStateRequest", "RemoveMinimumCompositionStateRequest"].every(
          (name) => source.includes(name)
        ) && !source.includes("m_mapCompositionStateRequests")
      );
    })
  ));

export const canShowOverGames = (): boolean => canAsk(mainWindow()) || Boolean(findHook());

// What happened the last time the overlay was up during a game with Steam's menus closed, for the settings.
let lastInGame: string | undefined;
export const lastTimeInGame = (): string | undefined => lastInGame;

const note = (win: SteamWindow) =>
  attempt(() => {
    if (!win.MainRunningAppID || win.MenuStore?.GetOpenSideMenu?.()) return;
    const kind = win.IsGamepadUIOverlayWindow?.() ? "game's window" : "main window";
    const level = win.CompositionStateStore?.GetCompositionState?.();
    // The main window also notes a game on the desktop, where only the game's own window matters
    if (kind === "main window" && windowStore()?.SteamUIWindows?.some((w: SteamWindow) => w?.IsGamepadUIOverlayWindow?.())) return;
    lastInGame = `${kind}, level ${level ?? "unknown"}${win.BrowserWindow?.document.hidden ? ", hidden" : ""}`;
  });

const HookRequest: FC<{ request: CompositionHook }> = ({ request }) => {
  request(NOTIFICATION, NAME);
  return null;
};

/** Keeps the Steam window this is in over a running game for as long as this is mounted. */
export const ShowOverGame: FC = () => {
  const here = useRef<HTMLSpanElement>(null);
  const [target, setTarget] = useState<{ win?: SteamWindow }>(); // undefined until looked for
  useEffect(() => {
    // Steam may still be starting, and makes a new window when it restarts its interface
    const look = () => {
      const win = steamWindowOf(here.current?.ownerDocument.defaultView) ?? (findHook() || !canAsk(mainWindow()) ? undefined : mainWindow());
      setTarget((now) => (now && now.win === win ? now : { win }));
      if (win) note(win);
    };
    look();
    const timer = setInterval(look, 2000);
    return () => clearInterval(timer);
  }, []);
  const store = target?.win?.CompositionStateStore;
  useEffect(() => {
    if (!store) return;
    attempt(() => store.AddMinimumCompositionStateRequest(NOTIFICATION, NAME));
    return () => void attempt(() => store.RemoveMinimumCompositionStateRequest(NOTIFICATION, NAME)); // Steam counts these
  }, [store]);
  const request = target && !store ? findHook() : undefined;
  return (
    <>
      <span ref={here} style={{ display: "none" }} />
      {request && <HookRequest request={request} />}
    </>
  );
};
