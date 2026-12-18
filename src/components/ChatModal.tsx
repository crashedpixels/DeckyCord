import { FC, useEffect, useRef, useState } from "react";
import {
  DialogButton,
  Focusable,
  ModalRoot,
} from "@decky/ui";
import { toaster } from "@decky/api";
import { FaPaperPlane, FaSync, FaTimes } from "react-icons/fa";
import {
  getMessages,
  onDiscordMessage,
  onMessageDeleted,
  onMessageUpdated,
  sendMessage,
} from "../api";
import type { DiscordChannel, DiscordMessage } from "../types";

interface ChatModalProps {
  channel: DiscordChannel;
  guildName?: string;
  closeModal?: () => void;
}

const QUICK_REPLIES = ["GG!", "Ready up!", "On my way!", "Give me 2 mins", "BRB"];

export const ChatModal: FC<ChatModalProps> = ({
  channel,
  guildName,
  closeModal,
}) => {
  const [messages, setMessages] = useState<DiscordMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const listEndRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  const loadHistory = async () => {
    setLoading(true);
    setError(null);
    const res = await getMessages(channel.id, 35);
    if (res.ok) {
      setMessages(res.messages);
    } else {
      setError(res.error || "Failed to load messages.");
    }
    setLoading(false);
  };

  useEffect(() => {
    loadHistory();
    const unsub = onDiscordMessage((msg) => {
      if (msg.channel_id === channel.id) {
        setMessages((prev) => {
          if (prev.some((m) => m.id === msg.id)) return prev;
          return [...prev.slice(-49), msg];
        });
      }
    });
    const unsubUpdate = onMessageUpdated((msg) => {
      if (msg.channel_id === channel.id) {
        setMessages((prev) => prev.map((m) => (m.id === msg.id ? { ...m, ...msg } : m)));
      }
    });
    const unsubDelete = onMessageDeleted((ev) => {
      if (ev.channel_id === channel.id) {
        setMessages((prev) => prev.filter((m) => m.id !== ev.id));
      }
    });
    return () => {
      unsub();
      unsubUpdate();
      unsubDelete();
    };
  }, [channel.id]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeModal?.();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [closeModal]);

  useEffect(() => {
    listEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length]);

  const handleSend = async (textToSend?: string) => {
    const content = (textToSend ?? draft).trim();
    if (!content || sending) return;
    setSending(true);
    const res = await sendMessage(channel.id, content);
    setSending(false);
    if (res.ok && res.message) {
      if (!textToSend) {
        setDraft("");
        if (inputRef.current) {
          inputRef.current.style.height = "42px";
        }
      }
      setMessages((prev) => {
        if (prev.some((m) => m.id === res.message!.id)) return prev;
        return [...prev, res.message!];
      });
    } else {
      toaster.toast({
        title: "DeckyCord",
        body: res.error || "Failed to send message.",
      });
    }
  };

  const formatTime = (iso: string) => {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  };

  return (
    <ModalRoot onCancel={closeModal} closeModal={closeModal}>
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          gap: "10px",
          width: "100%",
          minWidth: "500px",
          maxWidth: "660px",
          maxHeight: "72vh",
          boxSizing: "border-box",
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            borderBottom: "1px solid rgba(255,255,255,0.12)",
            paddingBottom: "8px",
          }}
        >
          <div>
            <div style={{ fontSize: "18px", fontWeight: 700, color: "#fff" }}>
              # {channel.name}
            </div>
            {guildName && (
              <div style={{ fontSize: "12px", color: "#9ba3b0" }}>
                {guildName}
              </div>
            )}
          </div>
          <Focusable style={{ display: "flex", gap: "8px" }}>
            <DialogButton
              style={{ minWidth: "40px", padding: "6px 10px" }}
              onClick={loadHistory}
            >
              <FaSync />
            </DialogButton>
            <DialogButton
              style={{ minWidth: "40px", padding: "6px 10px" }}
              onClick={closeModal}
            >
              <FaTimes />
            </DialogButton>
          </Focusable>
        </div>

        <div
          style={{
            flex: "1 1 auto",
            overflowY: "auto",
            background: "rgba(0, 0, 0, 0.28)",
            borderRadius: "8px",
            padding: "10px",
            minHeight: "120px",
            maxHeight: "230px",
            display: "flex",
            flexDirection: "column",
            gap: "8px",
          }}
        >
          {loading && (
            <div style={{ color: "#9ba3b0", fontSize: "13px" }}>
              Loading messages...
            </div>
          )}
          {error && (
            <div style={{ color: "#f87171", fontSize: "13px" }}>{error}</div>
          )}
          {!loading && !error && messages.length === 0 && (
            <div style={{ color: "#9ba3b0", fontSize: "13px" }}>
              No recent messages in this channel.
            </div>
          )}
          {messages.map((msg) => (
            <div
              key={msg.id}
              style={{
                display: "flex",
                flexDirection: "column",
                gap: "2px",
                padding: "6px 8px",
                borderRadius: "6px",
                background: "rgba(255,255,255,0.04)",
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: "12px",
                }}
              >
                <span style={{ fontWeight: 700, color: "#7289da" }}>
                  {msg.author_name}
                </span>
                <span style={{ color: "#78808c" }}>
                  {formatTime(msg.timestamp)}
                </span>
              </div>
              {msg.content && (
                <div
                  style={{
                    fontSize: "13px",
                    color: "#e5e7eb",
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                  }}
                >
                  {msg.content}
                </div>
              )}
              {msg.attachments.length > 0 && (
                <div style={{ fontSize: "11px", color: "#93c5fd" }}>
                  {msg.attachments.map((a) => `[Attachment: ${a.filename}]`).join(" ")}
                </div>
              )}
            </div>
          ))}
          <div ref={listEndRef} />
        </div>

        <Focusable
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "6px",
          }}
        >
          {QUICK_REPLIES.map((reply) => (
            <DialogButton
              key={reply}
              style={{
                minWidth: "auto",
                padding: "4px 10px",
                fontSize: "12px",
              }}
              onClick={() => handleSend(reply)}
            >
              {reply}
            </DialogButton>
          ))}
        </Focusable>

        <Focusable
          style={{
            display: "flex",
            flexDirection: "column",
            gap: "8px",
            width: "100%",
          }}
        >
          <textarea
            ref={inputRef}
            rows={1}
            value={draft}
            placeholder={`Message #${channel.name}`}
            onChange={(e) => {
              setDraft(e.target.value);
              const el = e.target;
              el.style.height = "auto";
              el.style.height = `${Math.min(Math.max(el.scrollHeight, 42), 100)}px`;
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            style={{
              width: "100%",
              minHeight: "42px",
              maxHeight: "100px",
              boxSizing: "border-box",
              padding: "10px 12px",
              borderRadius: "6px",
              border: "1px solid rgba(255,255,255,0.2)",
              background: "#ffffff",
              color: "#111827",
              fontSize: "14px",
              lineHeight: "1.4",
              fontFamily: "inherit",
              resize: "none",
              overflowY: "auto",
            }}
          />
          <DialogButton
            disabled={sending || !draft.trim()}
            style={{
              width: "100%",
              boxSizing: "border-box",
              margin: 0,
              padding: "8px 14px",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              gap: "8px",
            }}
            onClick={() => handleSend()}
          >
            <FaPaperPlane /> Send
          </DialogButton>
        </Focusable>
      </div>
    </ModalRoot>
  );
};
