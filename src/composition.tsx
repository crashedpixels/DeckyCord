import { findModuleExport } from "@decky/ui";
import { FC, ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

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
  IsDesktopOverlayWindow?(): boolean;
  BUseSeparateOverlayWindows?(): boolean;
  params?: { browserInfo?: { m_unPID: number; m_nBrowserID: number; m_eBrowserType?: number } };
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

const steamWindows = (): SteamWindow[] =>
  attempt(() => [...new Set<SteamWindow>([mainWindow(), ...(windowStore()?.SteamUIWindows ?? []), ...(windowStore()?.OverlayWindows ?? [])])].filter(Boolean)) ?? [];
const isGameWindow = (win: SteamWindow) => Boolean(attempt(() => win.IsGamepadUIOverlayWindow?.() || win.IsDesktopOverlayWindow?.()));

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

// What happened the last time the overlay was up during a game, for the settings.
let lastInGame: string | undefined;
export const lastTimeInGame = (): string | undefined => lastInGame;
const visibility = (view?: Window) => (view?.document.hidden ? "hidden" : "visible");

const HookRequest: FC<{ request: CompositionHook }> = ({ request }) => {
  request(NOTIFICATION, NAME);
  return null;
};

const useRequest = (store?: CompositionStore) =>
  useEffect(() => {
    if (!store) return;
    attempt(() => store.AddMinimumCompositionStateRequest(NOTIFICATION, NAME));
    return () => void attempt(() => store.RemoveMinimumCompositionStateRequest(NOTIFICATION, NAME)); // Steam counts these
  }, [store]);

// Steam's flags for its own notifications: composited, no taskbar icon, not focusable, scaled like its interface, always on
// top, no shadow, square corners, unmanaged, transparent, and drawn while Steam's menus are closed. Hidden until it is ready.
const POPUP_FLAGS = 2 | 8 | 256 | 512 | 4096 | 8192 | 16384 | 262144 | 1048576 | 4194304 | 16777216;
const opened = new Set<SteamWindow>();
let count = 0;

export interface Box {
  width: number;
  height: number;
  corner: string;
}

function openPopup(win: SteamWindow, box: Box): Window | undefined {
  const { m_unPID, m_nBrowserID, m_eBrowserType } = win.params!.browserInfo!;
  const view = win.BrowserWindow!;
  const width = Math.min(Math.ceil(box.width), view.innerWidth || Infinity);
  const height = Math.min(Math.ceil(box.height), view.innerHeight || Infinity);
  const left = box.corner.endsWith("right") ? Math.max(0, view.innerWidth - width) : 0;
  const top = box.corner.startsWith("bottom") ? Math.max(0, view.innerHeight - height) : 0;
  const size = `minwidth=${width}&minheight=${height}&maxwidth=${width}&maxheight=${height}`;
  const game = `pid=${m_unPID}&browser=${m_nBrowserID}${m_eBrowserType ? `&browserType=${m_eBrowserType}` : ""}`;
  const popup = window.open(
    `about:blank?createflags=${POPUP_FLAGS}&${size}&${game}&pinned=true`,
    `DeckyCord_${m_unPID}_${++count}`,
    `width=${width},height=${height},left=${left},top=${top},resizeable,status=0,toolbar=0,menubar=0,location=0`
  );
  if (!popup) return undefined;
  popup.document.write(
    '<!DOCTYPE html><html><head><title>DeckyCord</title><style>html,body{margin:0;overflow:hidden;background:transparent!important;font-family:"Motiva Sans",sans-serif}</style></head><body></body></html>'
  );
  popup.document.close();
  return popup;
}

/** One game's overlay in Big Picture on the desktop. Steam hides its whole window there while its menus are closed, but
 *  not a small window pinned to the game, which is how its notes and notifications stay on the screen. */
const GameWindow: FC<{ win: SteamWindow; box: Box; children: ReactNode }> = ({ win, box, children }) => {
  const [body, setBody] = useState<HTMLElement>();
  const [screen, setScreen] = useState("");
  useRequest(win.CompositionStateStore);
  useEffect(() => {
    const look = () => setScreen(attempt(() => `${win.BrowserWindow!.innerWidth}x${win.BrowserWindow!.innerHeight}`) ?? "");
    look();
    const timer = setInterval(look, 2000);
    return () => clearInterval(timer);
  }, [win]);
  const { width, height, corner } = box;
  useEffect(() => {
    if (!screen || opened.has(win)) return; // never two for one game
    const popup = attempt(() => openPopup(win, { width, height, corner }));
    if (!popup) {
      lastInGame = "game window, not opened";
      return;
    }
    opened.add(win);
    setBody(popup.document.body);
    const native = () => (popup as any).SteamClient?.Window;
    let shown = false;
    const show = () => {
      if (shown) return;
      shown = true;
      attempt(() => native()?.ShowWindow?.());
    };
    // Steam says when the window is ready; the timer is for a Steam that doesn't
    const onMessage = (event: MessageEvent) => event.data === "popup-created" && show();
    popup.addEventListener("message", onMessage);
    const late = setTimeout(show, 1500);
    const watch = setInterval(() => {
      lastInGame = `game window ${screen}, ${popup.closed ? "closed" : attempt(() => visibility(popup)) ?? "gone"}`;
    }, 2000);
    return () => {
      clearTimeout(late);
      clearInterval(watch);
      opened.delete(win);
      setBody(undefined);
      attempt(() => popup.removeEventListener("message", onMessage));
      attempt(() => (native()?.Close ? native().Close() : popup.close()));
    };
  }, [win, screen, width, height, corner]);
  return body ? createPortal(children, body) : null;
};

interface Place {
  here?: SteamWindow;
  games: SteamWindow[];
  elsewhere: boolean; // games have windows of their own, so there is nothing to ask of this one
  covered: boolean; // this is a game's window and has the popup
}
const same = (a: Place, b: Place) =>
  a.here === b.here && a.elsewhere === b.elsewhere && a.covered === b.covered && a.games.length === b.games.length && a.games.every((g, i) => g === b.games[i]);

/** Draws its children in Steam's interface and keeps them over a running game, for as long as this is mounted. */
export const OverGames: FC<{ box: Box; children: ReactNode }> = ({ box, children }) => {
  const mark = useRef<HTMLSpanElement>(null);
  const [place, setPlace] = useState<Place>(); // undefined until looked for
  useEffect(() => {
    // Steam may still be starting, games come and go, and Steam makes a new window when it restarts its interface
    const look = () => {
      const main = mainWindow();
      const view = mark.current?.ownerDocument.defaultView;
      const all = steamWindows();
      // Decky can draw plugins in a document that is none of Steam's windows; that is the main window's then
      const here = all.find((w) => w.BrowserWindow === view) ?? main;
      const elsewhere = here === main && Boolean(attempt(() => main?.BUseSeparateOverlayWindows?.()));
      const games = here === main ? all.filter((w) => w !== main && isGameWindow(w) && w.BrowserWindow && w.params?.browserInfo) : [];
      const next = { here, games, elsewhere, covered: Boolean(here && opened.has(here)) };
      setPlace((now) => (now && same(now, next) ? now : next));
      attempt(() => {
        if (here !== main || games.length) return;
        if (elsewhere) {
          if ((window as any).SteamUIStore.RunningApps?.length) lastInGame = "no game window: Steam's overlay isn't running in this game";
        } else if (main?.MainRunningAppID && !main.MenuStore?.GetOpenSideMenu?.()) {
          lastInGame = `main window, level ${main.CompositionStateStore?.GetCompositionState?.() ?? "unknown"}, ${visibility(main.BrowserWindow)}`;
        }
      });
    };
    look();
    const timer = setInterval(look, 2000);
    return () => clearInterval(timer);
  }, []);
  const ask = place && !place.elsewhere && !place.covered;
  const store = ask && canAsk(place.here) ? place.here!.CompositionStateStore : undefined;
  useRequest(store);
  const request = ask && !store ? findHook() : undefined;
  return (
    <>
      <span ref={mark} style={{ display: "none" }} />
      {request && <HookRequest request={request} />}
      {!place?.covered && children}
      {place?.games.map((win) => (
        <GameWindow key={`${win.params!.browserInfo!.m_unPID}-${win.params!.browserInfo!.m_nBrowserID}`} win={win} box={box}>
          {children}
        </GameWindow>
      ))}
    </>
  );
};
