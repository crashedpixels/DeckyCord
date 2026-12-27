import { FC, useEffect, useRef, useState } from "react";
import { DialogButton, Focusable, ModalRoot } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaPaperclip } from "react-icons/fa";
import {
  closeChannel,
  onMessage,
  onMessageDelete,
  onMessageUpdate,
  openChannel,
  showInDiscord,
} from "../api";
import type { DiscordMessage } from "../types";

interface Props {
  channelId: string;
  channelName: string;
  closeModal?: () => void;
}

const formatTime = (iso: string) => {
  const d = new Date(iso);
  return isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
};

/** Read-only view of a text channel. Replies happen in the Discord app. */
export const ChannelModal: FC<Props> = ({ channelId, channelName, closeModal }) => {
  const [messages, setMessages] = useState<DiscordMessage[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let active = true;
    openChannel(channelId).then((res) => {
      if (!active) return;
      setLoading(false);
      if (res.ok) setMessages(res.messages || []);
      else setError(res.error || "Could not load messages.");
    });
    const unsubs = [
      onMessage((m) => {
        if (m.channel_id !== channelId) return;
        setMessages((prev) => (prev.some((x) => x.id === m.id) ? prev : [...prev.slice(-79), m]));
      }),
      onMessageUpdate((m) => {
        if (m.channel_id !== channelId) return;
        setMessages((prev) =>
          prev.map((x) =>
            x.id === m.id
              ? { ...x, ...m, author_name: m.author_name || x.author_name, author_color: m.author_color || x.author_color }
              : x
          )
        );
      }),
      onMessageDelete((m) => {
        if (m.channel_id !== channelId) return;
        setMessages((prev) => prev.filter((x) => x.id !== m.id));
      }),
    ];
    return () => {
      active = false;
      unsubs.forEach((u) => u());
      closeChannel();
    };
  }, [channelId]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length]);

  const reply = async () => {
    const res = await showInDiscord(channelId);
    toaster.toast({
      title: "DeckyCord",
      body: res.ok
        ? "Opened in Discord. Press the Steam button and switch to Discord to type."
        : res.error || "Could not open the channel in Discord.",
    });
  };

  return (
    <ModalRoot onCancel={closeModal} closeModal={closeModal}>
      <div style={{ fontWeight: "bold", fontSize: "18px", marginBottom: "8px" }}>{channelName}</div>
      <Focusable
        style={{
          height: "55vh",
          overflowY: "auto",
          background: "rgba(0,0,0,0.25)",
          borderRadius: "6px",
          padding: "8px",
        }}
      >
        {loading && <div style={{ opacity: 0.7 }}>Loading…</div>}
        {error && <div style={{ color: "#ec5f6c" }}>{error}</div>}
        {!loading && !error && messages.length === 0 && <div style={{ opacity: 0.7 }}>No recent messages.</div>}
        {messages.map((m) => (
          <div key={m.id} style={{ marginBottom: "8px" }}>
            <div style={{ fontSize: "16px", marginBottom: "2px" }}>
              <b style={{ color: m.author_color || "#ffffff" }}>{m.author_name}</b>{" "}
              <span style={{ fontSize: "12px", opacity: 0.6 }}>{formatTime(m.timestamp)}</span>
            </div>
            <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
              {m.content}
              {m.attachments.map((a) => (
                <div key={a.url} style={{ opacity: 0.7 }}><FaPaperclip size={11} /> {a.filename}</div>
              ))}
            </div>
          </div>
        ))}
        <div ref={endRef} />
      </Focusable>
      <Focusable style={{ display: "flex", gap: "8px", marginTop: "10px" }} flow-children="horizontal">
        <DialogButton onClick={reply}>Reply in Discord</DialogButton>
        <DialogButton onClick={closeModal}>Close</DialogButton>
      </Focusable>
    </ModalRoot>
  );
};
