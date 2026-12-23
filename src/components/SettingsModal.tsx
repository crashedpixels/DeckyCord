import { FC, useEffect, useState } from "react";
import {
  ButtonItem,
  DialogButton,
  Focusable,
  ModalRoot,
  PanelSectionRow,
  SliderField,
  TextField,
  ToggleField,
} from "@decky/ui";
import { toaster } from "@decky/api";
import { QRCodeSVG } from "qrcode.react";
import {
  FaBell,
  FaDownload,
  FaTh,
  FaExchangeAlt,
  FaKey,
  FaMicrophone,
  FaPlay,
  FaPlug,
  FaPowerOff,
  FaQrcode,
  FaSave,
  FaSignInAlt,
  FaSignOutAlt,
  FaStop,
  FaSync,
  FaTimes,
  FaUser,
  FaVolumeUp,
} from "react-icons/fa";
import {
  cancelQrLogin,
  connectDiscord,
  disconnectDiscord,
  getAudioDevices,
  getQrState,
  getSettings,
  getStatus,
  importLocalSession,
  launchCompanionClient,
  loginWithCredentials,
  logoutDiscord,
  onDiscordStatus,
  onQrAuth,
  setDefaultAudioDevice,
  setVoiceVolume,
  startQrLogin,
  stopCompanionClient,
  submitMfa,
  updateSettings,
} from "../api";
import type { AudioDevice, DeckyCordSettings, QrAuthEvent } from "../types";

interface SettingsModalProps {
  closeModal?: () => void;
  companionRunning?: boolean;
  onSettingsChanged?: (settings: DeckyCordSettings) => void;
  onVolumeChange?: (val: number) => void;
}

type ModalTab = "account" | "audio" | "notifications" | "deck";
type CompanionMode = "native" | "discord" | "vesktop" | "none";

const COMPANION_ORDER: CompanionMode[] = [
  "native",
  "discord",
  "vesktop",
  "none",
];

const COMPANION_LABELS: Record<CompanionMode, string> = {
  native: "Native Discord (System)",
  discord: "Discord Flatpak",
  vesktop: "Vesktop Flatpak",
  none: "None (Text / Gateway Only)",
};

export const SettingsModal: FC<SettingsModalProps> = ({
  closeModal,
  companionRunning: initialCompanionRunning = false,
  onSettingsChanged,
  onVolumeChange,
}) => {
  const [tab, setTab] = useState<ModalTab>("account");

  // Account state
  const [qrState, setQrState] = useState<QrAuthEvent | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mfaTicket, setMfaTicket] = useState<string | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [tokenInput, setTokenInput] = useState("");
  const [hasToken, setHasToken] = useState(false);
  const [maskedToken, setMaskedToken] = useState("");
  const [authMode, setAuthMode] = useState<"bot" | "user">("user");

  // Audio & Companion state
  const [volume, setVolume] = useState(100);
  const [sinks, setSinks] = useState<AudioDevice[]>([]);
  const [sources, setSources] = useState<AudioDevice[]>([]);
  const [companionApp, setCompanionApp] = useState<CompanionMode>("native");
  const [autoLaunch, setAutoLaunch] = useState(false);
  const [companionRunning, setCompanionRunning] = useState(initialCompanionRunning);

  // Notifications state
  const [notifyMessages, setNotifyMessages] = useState(true);
  const [notifyCurrentServerOnly, setNotifyCurrentServerOnly] = useState(false);
  const [notifyAlwaysDms, setNotifyAlwaysDms] = useState(false);
  const [settings, setSettings] = useState<DeckyCordSettings | null>(null);
  const [connected, setConnected] = useState(false);
  const [statusText, setStatusText] = useState("Disconnected");

  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);

  const loadAudio = async () => {
    try {
      const res = await getAudioDevices();
      setSinks(res.sinks || []);
      setSources(res.sources || []);
    } catch {
      // Ignore if pactl unavailable
    }
  };

  useEffect(() => {
    getSettings()
      .then((s) => {
        setSettings(s);
        setHasToken(Boolean(s.has_token));
        setMaskedToken(s.masked_token || "");
        setAuthMode(s.auth_mode || "user");
        setCompanionApp(s.companion_app || "native");
        setAutoLaunch(Boolean(s.auto_launch_companion));
        setVolume(s.voice_volume ?? 100);
        setNotifyMessages(s.notify_messages ?? true);
        setNotifyCurrentServerOnly(Boolean(s.notify_current_server_only));
        setNotifyAlwaysDms(Boolean(s.notify_always_dms));
      })
      .catch((err) => {
        setFeedback({ ok: false, text: `Load error: ${String(err)}` });
      });

    loadAudio();
    getStatus()
      .then((st) => {
        setConnected(Boolean(st.connected));
        setStatusText(st.status || "Disconnected");
      })
      .catch(() => {});

    const unsubStatus = onDiscordStatus((st) => {
      setConnected(Boolean(st.connected));
      setStatusText(st.status || "Disconnected");
      setCompanionRunning(Boolean(st.companion_running));
    });

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeModal?.();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);

    const handleQrEvent = (ev: QrAuthEvent) => {
      setQrState(ev);
      if (ev.state === "success") {
        setFeedback({ ok: true, text: "Signed in via QR! Connecting..." });
        toaster.toast({ title: "DeckyCord", body: "Signed in via QR Code." });
        getSettings().then((s) => {
          setHasToken(Boolean(s.has_token));
          setMaskedToken(s.masked_token || "");
          onSettingsChanged?.(s);
        });
      } else if (ev.state === "error") {
        setFeedback({ ok: false, text: ev.error || "QR sign-in failed." });
      }
    };

    const unsubQr = onQrAuth(handleQrEvent);

    return () => {
      unsubQr();
      unsubStatus();
      window.removeEventListener("keydown", onKeyDown, true);
    };
  }, []);

  const persistPatch = async (
    patch: Partial<DeckyCordSettings>,
    toastMsg?: string
  ) => {
    setSaving(true);
    setFeedback(null);
    try {
      const res = await updateSettings(patch);
      if (res && res.ok && res.settings) {
        setSettings(res.settings);
        setHasToken(Boolean(res.settings.has_token));
        setMaskedToken(res.settings.masked_token || "");
        onSettingsChanged?.(res.settings);
        if (toastMsg) {
          setFeedback({ ok: true, text: toastMsg });
          toaster.toast({ title: "DeckyCord", body: toastMsg });
        }
      } else {
        setFeedback({ ok: false, text: res?.error || "Failed to save settings." });
      }
    } catch (err) {
      setFeedback({ ok: false, text: String(err) });
    } finally {
      setSaving(false);
    }
  };

  const handleImportLocalSession = async () => {
    if (saving) return;
    setSaving(true);
    setFeedback(null);
    try {
      const res = await importLocalSession();
      if (res.ok && res.settings) {
        setHasToken(Boolean(res.settings.has_token));
        setMaskedToken(res.settings.masked_token || "");
        const msg = `Imported ${res.username || "session"} from ${res.source || "Discord"}!`;
        setFeedback({ ok: true, text: msg });
        toaster.toast({ title: "DeckyCord", body: msg });
        onSettingsChanged?.(res.settings);
      } else {
        setFeedback({ ok: false, text: res.error || "Could not import local session." });
      }
    } catch (err) {
      setFeedback({ ok: false, text: String(err) });
    } finally {
      setSaving(false);
    }
  };

  const handleLogout = async () => {
    if (saving) return;
    setSaving(true);
    setFeedback(null);
    try {
      const res = await logoutDiscord();
      setHasToken(false);
      setMaskedToken("");
      setQrState(null);
      setMfaTicket(null);
      setMfaCode("");
      setPassword("");
      setTokenInput("");
      setFeedback({ ok: true, text: "Logged out of Discord." });
      toaster.toast({ title: "DeckyCord", body: "Logged out of Discord." });
      if (res.settings) {
        onSettingsChanged?.(res.settings);
      }
    } catch (err) {
      setFeedback({ ok: false, text: String(err) });
    } finally {
      setSaving(false);
    }
  };

  const handleStartQr = async () => {
    setFeedback(null);
    setQrState({ state: "starting" });
    const res = await startQrLogin();
    if (!res.ok) {
      setQrState(null);
      setFeedback({ ok: false, text: res.error || "Could not start QR login." });
    }
  };

  const handleCancelQr = async () => {
    await cancelQrLogin();
    setQrState(null);
  };

  const handleLogin = async () => {
    if (saving) return;
    if (mfaTicket) {
      if (!mfaCode.trim()) {
        setFeedback({ ok: false, text: "Enter your 6-digit 2FA code." });
        return;
      }
      setSaving(true);
      setFeedback(null);
      try {
        const res = await submitMfa(mfaTicket, mfaCode);
        if (res.ok && res.settings) {
          setMfaTicket(null);
          setMfaCode("");
          setPassword("");
          setHasToken(Boolean(res.settings.has_token));
        setMaskedToken(res.settings.masked_token || "");
          setFeedback({ ok: true, text: "Signed in! Connecting..." });
          toaster.toast({ title: "DeckyCord", body: "Signed in to Discord." });
          onSettingsChanged?.(res.settings);
        } else {
          setFeedback({ ok: false, text: res.error || "Invalid 2FA code." });
        }
      } catch (err) {
        setFeedback({ ok: false, text: String(err) });
      } finally {
        setSaving(false);
      }
      return;
    }

    if (!email.trim() || !password) {
      setFeedback({ ok: false, text: "Enter your Discord email and password." });
      return;
    }

    setSaving(true);
    setFeedback(null);
    try {
      const res = await loginWithCredentials(email, password);
      if (res.mfa_required && res.ticket) {
        setMfaTicket(res.ticket);
        setFeedback({ ok: true, text: "2FA required. Enter your authenticator code." });
      } else if (res.ok && res.settings) {
        setPassword("");
        setHasToken(Boolean(res.settings.has_token));
        setMaskedToken(res.settings.masked_token || "");
        setFeedback({ ok: true, text: "Signed in! Connecting..." });
        toaster.toast({ title: "DeckyCord", body: "Signed in to Discord." });
        onSettingsChanged?.(res.settings);
      } else {
        setFeedback({ ok: false, text: res.error || "Sign in failed." });
      }
    } catch (err) {
      setFeedback({ ok: false, text: String(err) });
    } finally {
      setSaving(false);
    }
  };

  const handleSaveToken = async () => {
    const patch: Partial<DeckyCordSettings> = { auth_mode: authMode };
    if (tokenInput.trim()) {
      patch.token = tokenInput.trim();
    }
    await persistPatch(patch, "Account settings saved.");
    setTokenInput("");
  };

  const cycleCompanion = async () => {
    const idx = COMPANION_ORDER.indexOf(companionApp);
    const next = COMPANION_ORDER[(idx + 1) % COMPANION_ORDER.length];
    setCompanionApp(next);
    await persistPatch({ companion_app: next });
  };

  const cycleDevice = async (kind: "sink" | "source", list: AudioDevice[]) => {
    if (list.length === 0) return;
    const curIdx = list.findIndex((d) => d.is_default);
    const next = list[(curIdx + 1) % list.length];
    const res = await setDefaultAudioDevice(kind, next.name);
    if (res.ok) {
      await loadAudio();
      toaster.toast({
        title: "DeckyCord",
        body: `${kind === "sink" ? "Output" : "Mic"}: ${next.description}`,
      });
    }
  };

  const handleToggleCompanion = async () => {
    if (companionRunning) {
      await stopCompanionClient();
      setCompanionRunning(false);
      toaster.toast({ title: "DeckyCord", body: "Voice companion stopped." });
    } else {
      const res = await launchCompanionClient();
      if (!res.ok) {
        toaster.toast({
          title: "DeckyCord",
          body: res.error || "Could not launch Discord voice companion.",
        });
      } else {
        setCompanionRunning(true);
        toaster.toast({
          title: "DeckyCord",
          body: "Voice companion launched in background.",
        });
      }
    }
  };

  const currentSink = sinks.find((d) => d.is_default)?.description || "System Default";
  const currentSource = sources.find((d) => d.is_default)?.description || "System Default";

  const qrActive =
    qrState &&
    (qrState.state === "starting" ||
      qrState.state === "qr" ||
      qrState.state === "scanned");

  useEffect(() => {
    if (!qrActive) return;
    const timer = setInterval(async () => {
      try {
        const st = await getQrState();
        if (st && st.state && st.state !== "idle") {
          setQrState(st);
          if (st.state === "success") {
            setFeedback({ ok: true, text: "Signed in via QR! Connecting..." });
            const s = await getSettings();
            setHasToken(Boolean(s.has_token));
            setMaskedToken(s.masked_token || "");
            onSettingsChanged?.(s);
          } else if (st.state === "error") {
            setFeedback({ ok: false, text: st.error || "QR sign-in failed." });
          }
        }
      } catch {
        // Ignore transient poll error
      }
    }, 750);
    return () => clearInterval(timer);
  }, [qrActive]);

  return (
    <ModalRoot onCancel={closeModal} closeModal={closeModal}>
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          gap: "12px",
          minWidth: "560px",
          maxWidth: "680px",
          maxHeight: "78vh",
        }}
      >
        {/* Header */}
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            borderBottom: "1px solid rgba(255,255,255,0.12)",
            paddingBottom: "8px",
          }}
        >
          <div style={{ fontSize: "18px", fontWeight: 700, color: "#fff" }}>
            DeckyCord Settings & Audio
          </div>
          <DialogButton
            style={{ minWidth: "40px", padding: "6px 10px" }}
            onClick={closeModal}
          >
            <FaTimes />
          </DialogButton>
        </div>

        {/* Navigation Tabs */}
        <Focusable style={{ display: "flex", gap: "8px" }}>
          <DialogButton
            style={{
              flex: 1,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              gap: "6px",
              padding: "8px",
              background: tab === "account" ? "#5865f2" : undefined,
            }}
            onClick={() => {
              setTab("account");
              setFeedback(null);
            }}
          >
            <FaUser size={13} /> Account
          </DialogButton>
          <DialogButton
            style={{
              flex: 1,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              gap: "6px",
              padding: "8px",
              background: tab === "audio" ? "#5865f2" : undefined,
            }}
            onClick={() => {
              setTab("audio");
              setFeedback(null);
            }}
          >
            <FaVolumeUp size={13} /> Audio & Mic
          </DialogButton>
          <DialogButton
            style={{
              flex: 1,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              gap: "6px",
              padding: "8px",
              background: tab === "notifications" ? "#5865f2" : undefined,
            }}
            onClick={() => {
              setTab("notifications");
              setFeedback(null);
            }}
          >
            <FaBell size={13} /> Notifications
          </DialogButton>
          <DialogButton
            style={{
              flex: 1,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              gap: "6px",
              padding: "8px",
              background: tab === "deck" ? "#5865f2" : undefined,
            }}
            onClick={() => {
              setTab("deck");
              setFeedback(null);
            }}
          >
            <FaTh size={13} /> DummyDeck
          </DialogButton>
        </Focusable>

        {/* Scrollable Body */}
        <div
          style={{
            flex: 1,
            overflowY: "auto",
            paddingRight: "4px",
            display: "flex",
            flexDirection: "column",
            gap: "6px",
          }}
        >
          {tab === "account" && (
            <>
              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  icon={connected ? <FaPowerOff color="#f87171" /> : <FaPlug color="#4ade80" />}
                  description={`Status: ${statusText}`}
                  disabled={saving}
                  onClick={async () => {
                    if (connected) {
                      await disconnectDiscord();
                    } else {
                      const res = await connectDiscord();
                      if (!res.ok && res.error) {
                        setFeedback({ ok: false, text: res.error });
                        toaster.toast({ title: "DeckyCord", body: res.error });
                      }
                    }
                  }}
                >
                  {connected ? "Disconnect" : "Connect to Discord"}
                </ButtonItem>
              </PanelSectionRow>
              {hasToken && (
                <PanelSectionRow>
                  <ButtonItem
                    layout="below"
                    icon={<FaSignOutAlt color="#f87171" />}
                    description={maskedToken ? `Signed in (${maskedToken})` : "Signed in"}
                    disabled={saving}
                    onClick={handleLogout}
                  >
                    Log Out
                  </ButtonItem>
                </PanelSectionRow>
              )}
              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  icon={<FaDownload />}
                  description="Auto-detect signed-in Native Discord, Flatpak, or Vesktop"
                  disabled={saving}
                  onClick={handleImportLocalSession}
                >
                  {saving ? "Importing..." : "Import Local Discord Session"}
                </ButtonItem>
              </PanelSectionRow>
              {!qrActive ? (
                <PanelSectionRow>
                  <ButtonItem
                    layout="below"
                    icon={<FaQrcode />}
                    description="Scan with the Discord mobile app"
                    onClick={handleStartQr}
                  >
                    Sign In with QR Code
                  </ButtonItem>
                </PanelSectionRow>
              ) : (
                <>
                  <PanelSectionRow>
                    <div
                      style={{
                        display: "flex",
                        flexDirection: "column",
                        alignItems: "center",
                        justifyContent: "center",
                        gap: "8px",
                        width: "212px",
                        minHeight: "212px",
                        margin: "0 auto",
                        padding: "16px",
                        background: "#ffffff",
                        borderRadius: "8px",
                        boxSizing: "border-box",
                      }}
                    >
                      {qrState?.state === "qr" && qrState.url ? (
                        <>
                          <QRCodeSVG
                            value={qrState.url}
                            size={180}
                            bgColor="#ffffff"
                            fgColor="#000000"
                            level="M"
                            style={{ width: "180px", height: "180px", display: "block" }}
                          />
                          <div style={{ color: "#374151", fontSize: "11px", textAlign: "center" }}>
                            Scan with Discord mobile app
                          </div>
                        </>
                      ) : (
                        <div style={{ color: "#111827", fontSize: "13px", padding: "12px", textAlign: "center" }}>
                          {qrState?.state === "scanned"
                            ? `Scanned by ${qrState.username || "Discord"} — tap "Yes, log me in" on your phone`
                            : "Generating QR code..."}
                        </div>
                      )}
                    </div>
                  </PanelSectionRow>
                  <PanelSectionRow>
                    <ButtonItem layout="below" icon={<FaTimes />} onClick={handleCancelQr}>
                      Cancel QR Sign-In
                    </ButtonItem>
                  </PanelSectionRow>
                </>
              )}

              {!mfaTicket ? (
                <>
                  <PanelSectionRow>
                    <TextField
                      label="Discord Email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                    />
                  </PanelSectionRow>
                  <PanelSectionRow>
                    <TextField
                      label="Password"
                      bIsPassword
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                    />
                  </PanelSectionRow>
                </>
              ) : (
                <PanelSectionRow>
                  <TextField
                    label="2FA Code"
                    description="Enter the 6-digit code from your authenticator app"
                    value={mfaCode}
                    onChange={(e) => setMfaCode(e.target.value)}
                  />
                </PanelSectionRow>
              )}

              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  icon={<FaSignInAlt />}
                  disabled={saving}
                  onClick={handleLogin}
                >
                  {saving
                    ? "Signing in..."
                    : mfaTicket
                    ? "Verify 2FA & Sign In"
                    : "Sign In with Email"}
                </ButtonItem>
              </PanelSectionRow>

              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  icon={<FaKey />}
                  onClick={() => setShowAdvanced((p) => !p)}
                >
                  {showAdvanced ? "Hide Advanced (Bot / Token)" : "Advanced (Bot / Token)"}
                </ButtonItem>
              </PanelSectionRow>

              {showAdvanced && (
                <>
                  <PanelSectionRow>
                    <TextField
                      label="Manual Token"
                      description={
                        maskedToken ? `Saved: ${maskedToken}` : "Optional Bot or User token"
                      }
                      value={tokenInput}
                      onChange={(e) => setTokenInput(e.target.value)}
                    />
                  </PanelSectionRow>
                  <PanelSectionRow>
                    <ButtonItem
                      layout="below"
                      icon={<FaExchangeAlt />}
                      onClick={() =>
                        setAuthMode((prev) => (prev === "user" ? "bot" : "user"))
                      }
                    >
                      Auth Mode: {authMode === "user" ? "User Token" : "Bot Token"}
                    </ButtonItem>
                  </PanelSectionRow>
                  <PanelSectionRow>
                    <ButtonItem
                      layout="below"
                      icon={<FaSave />}
                      disabled={saving}
                      onClick={handleSaveToken}
                    >
                      Save Token & Auth Mode
                    </ButtonItem>
                  </PanelSectionRow>
                </>
              )}
            </>
          )}

          {tab === "audio" && (
            <>
              <PanelSectionRow>
                <SliderField
                  label="System Output Volume"
                  value={volume}
                  min={0}
                  max={150}
                  step={5}
                  showValue
                  onChange={async (val) => {
                    setVolume(val);
                    onVolumeChange?.(val);
                    await setVoiceVolume(val);
                  }}
                />
              </PanelSectionRow>

              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  icon={<FaVolumeUp />}
                  description={
                    sinks.length > 0
                      ? "Tap to cycle PipeWire output device"
                      : "No PipeWire output devices detected"
                  }
                  disabled={sinks.length === 0}
                  onClick={() => cycleDevice("sink", sinks)}
                >
                  Output: {currentSink}
                </ButtonItem>
              </PanelSectionRow>

              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  icon={<FaMicrophone />}
                  description={
                    sources.length > 0
                      ? "Tap to cycle PipeWire microphone"
                      : "No PipeWire microphones detected"
                  }
                  disabled={sources.length === 0}
                  onClick={() => cycleDevice("source", sources)}
                >
                  Mic: {currentSource}
                </ButtonItem>
              </PanelSectionRow>

              <PanelSectionRow>
                <ButtonItem layout="below" icon={<FaSync />} onClick={loadAudio}>
                  Refresh Audio Devices
                </ButtonItem>
              </PanelSectionRow>

              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  icon={<FaExchangeAlt />}
                  description="Tap to cycle voice companion client"
                  onClick={cycleCompanion}
                >
                  Voice Companion: {COMPANION_LABELS[companionApp]}
                </ButtonItem>
              </PanelSectionRow>

              <PanelSectionRow>
                <ToggleField
                  label="Auto-Launch Companion on Voice"
                  checked={autoLaunch}
                  onChange={async (val) => {
                    setAutoLaunch(val);
                    await persistPatch({ auto_launch_companion: val });
                  }}
                />
              </PanelSectionRow>

              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  onClick={handleToggleCompanion}
                  icon={companionRunning ? <FaStop /> : <FaPlay />}
                >
                  {companionRunning
                    ? "Stop Voice Companion"
                    : "Launch Voice Companion"}
                </ButtonItem>
              </PanelSectionRow>
            </>
          )}

          {tab === "notifications" && (
            <>
              <PanelSectionRow>
                <ToggleField
                  label="Toast on New Messages"
                  description="Show SteamOS toast notifications when Discord messages arrive"
                  checked={notifyMessages}
                  onChange={async (val) => {
                    setNotifyMessages(val);
                    await persistPatch(
                      { notify_messages: val },
                      val ? "Toast notifications enabled." : "Toast notifications disabled."
                    );
                  }}
                />
              </PanelSectionRow>

              <PanelSectionRow>
                <ToggleField
                  label="Only Notify for Current Server"
                  description="Only show message toasts from the currently selected server or DMs"
                  checked={notifyCurrentServerOnly}
                  disabled={!notifyMessages}
                  onChange={async (val) => {
                    setNotifyCurrentServerOnly(val);
                    await persistPatch(
                      { notify_current_server_only: val },
                      val
                        ? "Notifications limited to current server."
                        : "Notifications enabled for all servers."
                    );
                  }}
                />
              </PanelSectionRow>

              <PanelSectionRow>
                <ToggleField
                  label="Always Allow DM Notifications"
                  description="Show toast notifications for Direct Messages even when filtering to current server"
                  checked={notifyAlwaysDms}
                  disabled={!notifyMessages || !notifyCurrentServerOnly}
                  onChange={async (val) => {
                    setNotifyAlwaysDms(val);
                    await persistPatch(
                      { notify_always_dms: val },
                      val
                        ? "DM notifications will always show."
                        : "DM notifications follow server filter."
                    );
                  }}
                />
              </PanelSectionRow>
            </>
          )}

          {tab === "deck" && (
            <>
              <PanelSectionRow>
                <ToggleField
                  label="Allow DummyDeck"
                  description="Mute, deafen, join and leave voice from DummyDeck's pads. Devices on your network that know the code can do this and see your voice channels."
                  checked={Boolean(settings?.deck_api)}
                  onChange={(val) => persistPatch({ deck_api: val })}
                />
              </PanelSectionRow>
              {settings?.deck_api && (
                <PanelSectionRow>
                  {settings.deck_api_error ? (
                    <div style={{ fontSize: "13px", color: "#f87171" }}>{settings.deck_api_error}</div>
                  ) : (
                    <div style={{ fontSize: "13px", lineHeight: 1.7 }}>
                      In DummyDeck's Integrations, turn on DeckyCord and enter:
                      <br />
                      Address: <b>{settings.deck_api_address}</b>, port: <b>{settings.deck_api_port}</b>
                      <br />
                      Code: <b style={{ fontFamily: "monospace", fontSize: "16px" }}>{settings.deck_api_code}</b>
                    </div>
                  )}
                </PanelSectionRow>
              )}
            </>
          )}

          {feedback && (
            <PanelSectionRow>
              <div
                style={{
                  fontSize: "12px",
                  color: feedback.ok ? "#4ade80" : "#f87171",
                  wordBreak: "break-word",
                  paddingTop: "4px",
                }}
              >
                {feedback.text}
              </div>
            </PanelSectionRow>
          )}
        </div>
      </div>
    </ModalRoot>
  );
};
