import { FC, ReactNode, useEffect, useRef, useState } from "react";
import { ButtonItem, PanelSection, PanelSectionRow } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaPhone, FaPhoneSlash } from "react-icons/fa";
import { answerCall, ignoreCall } from "../api";
import { useButtons } from "../controllers";
import type { IncomingCall } from "../types";

const OK = "#8fbb57";
const BAD = "#ec5f6c";

// The game keeps the controller while the popup is up, so it is answered by holding two buttons that games rarely use together.
// These are the bits of ulButtons in Steam's controller state.
const SELECT = 1 << 12;
const A = 1 << 7;
const B = 1 << 5;
const HOLD_MS = 700;

const answer = (how: string) =>
  answerCall(how)
    .then((res) => !res.ok && toaster.toast({ title: "DeckyCord", body: res.error || "Could not answer." }))
    .catch(() => {});
const ignore = () => void ignoreCall().catch(() => {});

/** Calls back once each time Select + A or Select + B has been held long enough, on any controller. */
function useHold(onAnswer: () => void, onIgnore: () => void) {
  const [works, setWorks] = useState(false);
  const [used, setUsed] = useState<number>(); // the controller that last pressed something
  const act = useRef({ onAnswer, onIgnore });
  act.current = { onAnswer, onIgnore };
  useEffect(() => {
    const pressed = new Map<number, number>();
    const held = new Map<number, { combo: number; timer?: ReturnType<typeof setTimeout> }>();
    let listener: { unregister(): void } | undefined;
    try {
      listener = (window as any).SteamClient.Input.RegisterForControllerStateChanges((changes: { unControllerIndex: number; ulButtons: number }[]) => {
        for (const { unControllerIndex: pad, ulButtons: buttons } of changes) {
          if (pressed.has(pad) && pressed.get(pad) !== buttons) setUsed(pad); // the first report is only where it stands
          pressed.set(pad, buttons);
          const combo = !(buttons & SELECT) ? 0 : (buttons & (A | B)) === A ? A : (buttons & (A | B)) === B ? B : 0;
          const before = held.get(pad);
          if (before?.combo === combo) continue;
          clearTimeout(before?.timer);
          held.set(pad, {
            combo,
            timer: combo ? setTimeout(() => (combo === A ? act.current.onAnswer() : act.current.onIgnore()), HOLD_MS) : undefined,
          });
        }
      });
      setWorks(Boolean(listener));
    } catch {
      // This Steam doesn't tell plugins about buttons. The menu still has both.
    }
    return () => {
      held.forEach(({ timer }) => clearTimeout(timer));
      listener?.unregister();
    };
  }, []);
  return { works, used };
}

const Choice: FC<{ color: string; hint: ReactNode; label: string; onClick: () => void }> = ({ color, hint, label, onClick }) => (
  <div
    onClick={onClick}
    style={{ flex: 1, padding: "0.5em 0.6em", borderRadius: "0.4em", background: color, color: "#fff", textAlign: "center", pointerEvents: "auto", cursor: "pointer" }}
  >
    <div style={{ fontWeight: 700 }}>{label}</div>
    {hint && <div style={{ fontSize: "0.8em", whiteSpace: "nowrap" }}>{hint}</div>}
  </div>
);

/** The popup for a call, in the voice overlay's place. */
export const CallCard: FC<{ call: IncomingCall }> = ({ call }) => {
  const { works: steamTells, used } = useHold(() => answer("held buttons, told by Steam"), ignore);
  const works = steamTells || call.buttons; // both may notice the same press, which is fine: the second does nothing
  const { select, a, b } = useButtons(used);
  const [broken, setBroken] = useState(false);
  const face = { width: "2.8em", height: "2.8em", borderRadius: "50%", flexShrink: 0 };
  return (
    <div style={{ width: "19em", boxSizing: "border-box", padding: "0.8em", borderRadius: "0.6em", background: "#1b1e23", color: "#fff", boxShadow: "0 0 0 0.12em #8fbb57" }}>
      <div style={{ display: "flex", alignItems: "center", gap: "0.7em", marginBottom: "0.7em" }}>
        {call.avatar && !broken ? (
          <img src={call.avatar} style={face} onError={() => setBroken(true)} />
        ) : (
          <div style={{ ...face, background: "#5865f2", display: "flex", alignItems: "center", justifyContent: "center" }}>
            <FaPhone />
          </div>
        )}
        <div style={{ minWidth: 0 }}>
          <div style={{ fontWeight: 700, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{call.name}</div>
          <div style={{ color: "#bdc3c7" }}>{call.answering ? "Answering…" : call.error ? <span style={{ color: BAD }}>{call.error}</span> : works ? "is calling you" : "is calling. Answer in the DeckyCord menu"}</div>
        </div>
      </div>
      <div style={{ display: "flex", gap: "0.5em" }}>
        <Choice color="#3f7d3a" label={call.error ? "Try again" : "Answer"} hint={works && <>Hold {select} + {a}</>} onClick={() => answer("tapping the popup")} />
        <Choice color="#a33b47" label="Decline" hint={works && <>Hold {select} + {b}</>} onClick={ignore} />
      </div>
    </div>
  );
};

/** The same choice at the top of the menu. */
export const CallPanel: FC<{ call: IncomingCall }> = ({ call }) => (
  <PanelSection title={`${call.name} is calling`}>
    <PanelSectionRow>
      <ButtonItem layout="below" icon={<FaPhone color={OK} />} disabled={call.answering} description={call.error} onClick={() => answer("menu")}>
        {call.answering ? "Answering…" : call.error ? "Try again" : "Answer"}
      </ButtonItem>
    </PanelSectionRow>
    <PanelSectionRow>
      <ButtonItem layout="below" icon={<FaPhoneSlash color={BAD} />} onClick={ignore}>
        Decline
      </ButtonItem>
    </PanelSectionRow>
  </PanelSection>
);
