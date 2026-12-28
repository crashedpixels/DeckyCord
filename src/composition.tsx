import { findModuleExport } from "@decky/ui";
import { FC, useEffect, useState } from "react";

// Steam only draws its interface over a running game while something asks for it, as its own notifications do.
// "Notification" lets the game keep the buttons and the touchscreen.
const NOTIFICATION = 1;
const NAME = "DeckyCord";

interface CompositionStore {
  AddMinimumCompositionStateRequest(composition: number, name: string): void;
  RemoveMinimumCompositionStateRequest(composition: number, name: string): void;
}

/** Where Steam's main window keeps these requests. Missing while Steam is still starting. */
const findStore = (): CompositionStore | undefined => {
  try {
    const store = (window as any).SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance?.CompositionStateStore;
    return typeof store?.AddMinimumCompositionStateRequest === "function" && typeof store.RemoveMinimumCompositionStateRequest === "function"
      ? store
      : undefined;
  } catch {
    return undefined;
  }
};

// The hook that Steam's notifications use, for a Steam without the above. It has no public name, so it is recognised
// by what it calls. Newer versions of Steam hide it from plugins.
type CompositionHook = (composition: number, name: string) => unknown;
let hook: CompositionHook | undefined;
const findHook = (): CompositionHook | undefined =>
  (hook ??= findModuleExport((candidate: unknown) => {
    if (typeof candidate !== "function") return false;
    const source = candidate.toString();
    return (
      ["AddMinimumCompositionStateRequest", "ChangeMinimumCompositionStateRequest", "RemoveMinimumCompositionStateRequest"].every(
        (name) => source.includes(name)
      ) && !source.includes("m_mapCompositionStateRequests")
    );
  }));

export const canShowOverGames = (): boolean => Boolean(findStore() ?? findHook());

const HookRequest: FC<{ request: CompositionHook }> = ({ request }) => {
  request(NOTIFICATION, NAME);
  return null;
};

/** Keeps Steam's interface over a running game for as long as this is mounted. */
export const ShowOverGame: FC = () => {
  const [store, setStore] = useState(findStore);
  useEffect(() => {
    // Steam may still be starting, and makes a new window when it restarts its interface
    const timer = setInterval(() => setStore(findStore()), 2000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (!store) return;
    store.AddMinimumCompositionStateRequest(NOTIFICATION, NAME);
    return () => store.RemoveMinimumCompositionStateRequest(NOTIFICATION, NAME); // Steam counts these, so once each
  }, [store]);
  const request = store ? undefined : findHook();
  return request ? <HookRequest request={request} /> : null;
};
