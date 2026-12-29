import { FC, useEffect, useState } from "react";
import {
  DialogButton,
  DropdownItem,
  Focusable,
  ModalRoot,
  SliderField,
  TextField,
  ToggleField,
} from "@decky/ui";
import { openFilePicker, toaster } from "@decky/api";
import {
  exportSettings,
  getSettings,
  getUserHome,
  importSettings,
  launchDiscord,
  onStatus,
  reconnect,
  resetAuthorization,
  saveSetup,
  setVoiceSettings,
  skipDiscordHostUpdate,
  stopDiscord,
  updateSettings,
} from "../api";
import type { DeckyCordSettings, DeckyCordStatus } from "../types";
import { CallSettings } from "./CallSettings";
import { OverlaySettings } from "./OverlaySettings";

const toast = (body: string) => toaster.toast({ title: "DeckyCord", body });

const Heading: FC<{ children: any }> = ({ children }) => (
  <div style={{ fontWeight: "bold", fontSize: "16px", margin: "14px 0 6px" }}>{children}</div>
);

const Small: FC<{ children: any }> = ({ children }) => (
  <div style={{ fontSize: "12px", opacity: 0.8, lineHeight: "18px" }}>{children}</div>
);

export const SettingsModal: FC<{ status: DeckyCordStatus; closeModal?: () => void }> = ({
  status: initialStatus,
  closeModal,
}) => {
  const [status, setStatus] = useState<DeckyCordStatus>(initialStatus);
  useEffect(() => onStatus(setStatus), []);
  const [settings, setSettings] = useState<DeckyCordSettings | null>(null);
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    getSettings().then((s) => {
      setSettings(s);
      setClientId(s.client_id);
    });
  }, []);

  const patch = async (p: Partial<DeckyCordSettings>) => {
    const res = await updateSettings(p);
    if (res.ok && res.settings) setSettings(res.settings);
  };

  const save = async () => {
    setSaving(true);
    const res = await saveSetup(clientId, clientSecret, settings?.redirect_uri || "");
    setSaving(false);
    if (res.ok) {
      setClientSecret("");
      if (res.settings) setSettings(res.settings);
      toast("Saved. Approve DeckyCord in the Discord window when it asks.");
    } else {
      toast(res.error || "Could not save.");
    }
  };

  const vs = status.voice_settings;
  const deviceOptions = (kind: "input" | "output") =>
    (vs?.[kind].devices || []).map((d) => ({ data: d.id, label: d.name }));

  return (
    <ModalRoot onCancel={closeModal} closeModal={closeModal}>
      <div style={{ maxHeight: "70vh", overflowY: "auto", paddingRight: "6px" }}>
        <Heading>Connect to Discord</Heading>
        <Small>
          DeckyCord controls the official Discord app running in the background. It never sees your
          password. One-time setup (in Desktop Mode or on a phone/PC):
          <ol style={{ margin: "4px 0", paddingLeft: "18px" }}>
            <li>Install Discord (SteamOS: the Discover store. CachyOS/Arch: <b>sudo pacman -S discord</b>) and sign in once.</li>
            <li>
              Open discord.com/developers/applications, click <b>New Application</b> and name it
              "DeckyCord".
            </li>
            <li>
              Under <b>OAuth2</b>, copy the <b>Client ID</b> and reset/copy the <b>Client Secret</b>,
              and add <b>{settings?.redirect_uri || "http://localhost"}</b> as a redirect.
            </li>
            <li>Paste both below and press Save. Then approve DeckyCord in the Discord window.</li>
          </ol>
        </Small>
        <TextField label="Application (Client) ID" value={clientId} onChange={(e) => setClientId(e.target.value)} />
        <TextField
          label={settings?.has_client_secret ? "Client Secret (saved - leave empty to keep)" : "Client Secret"}
          value={clientSecret}
          bIsPassword
          onChange={(e) => setClientSecret(e.target.value)}
        />
        <Focusable style={{ display: "flex", gap: "8px", marginTop: "8px" }} flow-children="horizontal">
          <DialogButton disabled={saving} onClick={save}>
            {saving ? "Saving…" : "Save and connect"}
          </DialogButton>
          <DialogButton
            disabled={!settings?.authorized}
            onClick={async () => {
              await resetAuthorization();
              toast("Authorization reset. Approve DeckyCord in Discord again.");
            }}
          >
            Authorize again
          </DialogButton>
        </Focusable>
        <Small>
          Status: {status.message || status.state}
          {status.user ? ` (signed in as ${status.user.global_name})` : ""}
        </Small>

        <Heading>Discord app</Heading>
        <DropdownItem
          label="Which Discord to use"
          rgOptions={[
            { data: "auto", label: "Automatic" },
            { data: "native", label: "Native package (pacman / AUR)" },
            { data: "flatpak", label: "Flatpak (Discover store)" },
          ]}
          selectedOption={settings?.discord_app || "auto"}
          onChange={(o) => patch({ discord_app: o.data })}
        />
        <ToggleField
          label="Start Discord automatically"
          description="Launches Discord minimized in the background when needed."
          checked={settings?.auto_launch ?? true}
          onChange={(v) => patch({ auto_launch: v })}
        />
        <Focusable style={{ display: "flex", gap: "8px", marginTop: "8px" }} flow-children="horizontal">
          <DialogButton
            onClick={async () => {
              const r = await launchDiscord();
              toast(r.ok ? "Starting Discord..." : r.error || "Could not start Discord.");
            }}
          >
            Start Discord
          </DialogButton>
          <DialogButton
            onClick={async () => {
              await stopDiscord();
              toast("Discord closed.");
            }}
          >
            Close Discord
          </DialogButton>
          <DialogButton onClick={() => reconnect()}>Reconnect</DialogButton>
        </Focusable>
        <Focusable style={{ marginTop: "8px" }}>
          <DialogButton
            onClick={async () => {
              const r = await skipDiscordHostUpdate();
              toast(
                !r.ok
                  ? r.error || "Could not change the Discord setting."
                  : r.changed
                  ? "Done. Discord will start even when Arch's package is behind an update."
                  : "Already set."
              );
            }}
          >
            Fix "update available" blocking Discord (Arch)
          </DialogButton>
        </Focusable>

        <Heading>Notifications</Heading>
        <ToggleField
          label="Show Discord notifications as Steam toasts"
          checked={settings?.notify_messages ?? true}
          onChange={(v) => patch({ notify_messages: v })}
        />
        <ToggleField
          label="Only for the server open in the menu"
          checked={settings?.notify_current_server_only ?? false}
          disabled={!settings?.notify_messages}
          onChange={(v) => patch({ notify_current_server_only: v })}
        />
        <ToggleField
          label="Always for direct messages"
          checked={settings?.notify_always_dms ?? false}
          disabled={!settings?.notify_messages || !settings?.notify_current_server_only}
          onChange={(v) => patch({ notify_always_dms: v })}
        />

        <Heading>Calls</Heading>
        <CallSettings on={settings?.notify_calls ?? true} onChange={(v) => patch({ notify_calls: v })} />

        <Heading>Voice overlay</Heading>
        <OverlaySettings />

        <Heading>Backup</Heading>
        <Small>
          Your DeckyCord settings and favorite servers as a file in your Documents folder. Your Discord connection isn't in it,
          so a new device still needs the setup above.
        </Small>
        <Focusable style={{ display: "flex", gap: "8px", marginTop: "8px" }} flow-children="horizontal">
          <DialogButton
            onClick={async () => {
              const r = await exportSettings();
              toast(r.path ? `Saved as ${r.path}` : r.error || "Could not save the file.");
            }}
          >
            Save to a file
          </DialogButton>
          <DialogButton
            onClick={async () => {
              const start = `${await getUserHome()}/Documents`;
              const picked = await openFilePicker(0, start, true, true, undefined, ["json"]).catch(() => null); // 0: a file
              if (!picked) return;
              const r = await importSettings(picked.realpath);
              if (r.settings) setSettings(r.settings);
              toast(r.ok ? "Settings loaded." : r.error || "Could not load the file.");
            }}
          >
            Load from a file
          </DialogButton>
        </Focusable>

        <Heading>Audio (Discord voice settings)</Heading>
        {!vs && <Small>Connect to Discord to change audio settings.</Small>}
        {vs && (
          <>
            <DropdownItem
              label="Microphone"
              rgOptions={deviceOptions("input")}
              selectedOption={vs.input.device_id}
              onChange={(o) => setVoiceSettings({ input: { device_id: o.data } })}
            />
            <SliderField
              label="Microphone volume"
              value={Math.round(vs.input.volume)}
              min={0}
              max={100}
              step={5}
              showValue
              onChange={(v) => setVoiceSettings({ input: { volume: v } })}
            />
            <DropdownItem
              label="Output device"
              rgOptions={deviceOptions("output")}
              selectedOption={vs.output.device_id}
              onChange={(o) => setVoiceSettings({ output: { device_id: o.data } })}
            />
            <SliderField
              label="Output volume"
              value={Math.round(vs.output.volume)}
              min={0}
              max={200}
              step={5}
              showValue
              onChange={(v) => setVoiceSettings({ output: { volume: v } })}
            />
          </>
        )}
      </div>
      <Focusable style={{ marginTop: "10px" }}>
        <DialogButton onClick={closeModal}>Close</DialogButton>
      </Focusable>
    </ModalRoot>
  );
};
