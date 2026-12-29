import { FC, useEffect, useState } from "react";
import { FaMicrophoneSlash, FaVolumeMute } from "react-icons/fa";
import { toaster } from "@decky/api";
import { getOverlay, onOverlay } from "../api";
import { canShowOverGames, OverGames } from "../composition";
import type { IncomingCall, OverlayState, VoiceParticipant } from "../types";
import { CallCard } from "./CallCard";

const CORNERS = {
  "top-left": { top: 0, left: 0, alignItems: "flex-start" },
  "top-right": { top: 0, right: 0, alignItems: "flex-end" },
  "bottom-left": { bottom: 0, left: 0, alignItems: "flex-start" },
  "bottom-right": { bottom: 0, right: 0, alignItems: "flex-end" },
} as const;

const Avatar: FC<{ person: VoiceParticipant; talking: boolean }> = ({ person, talking }) => {
  const [broken, setBroken] = useState<string | null>(null);
  const silent = person.self_mute || person.mute || person.self_deaf || person.deaf;
  const look = {
    width: "2.4em",
    height: "2.4em",
    borderRadius: "50%",
    flexShrink: 0,
    boxShadow: talking ? "0 0 0 0.2em #8fbb57" : "0 0 0 0.1em rgba(0,0,0,0.5)",
    opacity: silent ? 0.6 : 1,
  };
  return person.avatar && broken !== person.avatar ? (
    <img src={person.avatar} style={look} onError={() => setBroken(person.avatar ?? null)} />
  ) : (
    <div style={{ ...look, background: "#5865f2", color: "#fff", display: "flex", alignItems: "center", justifyContent: "center", fontWeight: 700 }}>
      {Array.from(person.username)[0]?.toUpperCase() ?? "?"}
    </div>
  );
};

const Person: FC<{ person: VoiceParticipant; talking: boolean; names: boolean }> = ({ person, talking, names }) => {
  const muted = person.self_mute || person.mute;
  const deaf = person.self_deaf || person.deaf;
  return (
    <div style={{ display: "flex", alignItems: "center", gap: "0.5em" }}>
      <Avatar person={person} talking={talking} />
      {(names || muted || deaf) && (
        <div style={{ display: "flex", alignItems: "center", gap: "0.4em", maxWidth: "14em", boxSizing: "border-box", padding: "0.2em 0.55em", borderRadius: "0.4em", background: "rgba(0,0,0,0.6)", color: talking ? "#fff" : "#bdc3c7" }}>
          {names && <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{person.username}</span>}
          {muted && !deaf && <FaMicrophoneSlash color="#ec5f6c" />}
          {deaf && <FaVolumeMute color="#ec5f6c" />}
        </div>
      )}
    </div>
  );
};

const People: FC<{ state: OverlayState; people: VoiceParticipant[] }> = ({ state, people }) => {
  const { position, size, opacity, names } = state.look;
  return (
    <div
      style={{
        position: "fixed",
        zIndex: 7000,
        pointerEvents: "none",
        display: "flex",
        flexDirection: "column",
        gap: "0.5em",
        padding: "0.9em",
        fontSize: `${(14 * size) / 100}px`,
        opacity: opacity / 100,
        ...(CORNERS[position] ?? CORNERS["top-left"]),
      }}
    >
      {people.map((p) => (
        <Person key={p.user_id} person={p} talking={state.speaking.includes(p.user_id)} names={names} />
      ))}
      {state.more > 0 && <div style={{ padding: "0.2em 0.55em", borderRadius: "0.4em", background: "rgba(0,0,0,0.6)", color: "#bdc3c7" }}>+{state.more}</div>}
    </div>
  );
};

const Call: FC<{ state: OverlayState; call: IncomingCall }> = ({ state, call }) => (
  <div style={{ position: "fixed", zIndex: 7000, pointerEvents: "none", padding: "0.9em", fontSize: `${(14 * state.look.size) / 100}px`, ...(CORNERS[state.look.position] ?? CORNERS["top-left"]) }}>
    <CallCard key={call.channel_id} call={call} />
  </div>
);

/** Who is in the call and who is talking, in a corner of the screen, also over games. */
export const VoiceOverlay: FC = () => {
  const [state, setState] = useState<OverlayState | null>(null);
  useEffect(() => {
    let pushed = false;
    const stop = onOverlay((next) => {
      pushed = true;
      setState(next);
    });
    getOverlay()
      .then((first) => !pushed && setState(first))
      .catch(() => {});
    return stop;
  }, []);
  const calling = state?.call?.name;
  useEffect(() => {
    if (calling && !canShowOverGames()) toaster.toast({ title: `${calling} is calling`, body: "Answer in the DeckyCord menu" });
  }, [calling]);
  if (!state || (!state.call && state.people.length === 0)) return null; // asking Steam to draw over a game costs the game a little
  const em = (14 * state.look.size) / 100;
  if (state.call) {
    return (
      <OverGames box={{ width: 21 * em, height: 12 * em, corner: state.look.position }}>
        <Call state={state} call={state.call} />
      </OverGames>
    );
  }
  // Room for the eight people main.py sends at most, the "+3" line and the widest name
  return (
    <OverGames box={{ width: 20 * em, height: 28 * em, corner: state.look.position }}>
      <People state={state} people={state.people} />
    </OverGames>
  );
};
