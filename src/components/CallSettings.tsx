import { FC, useEffect, useState } from "react";
import { ButtonItem, Field, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { useButtons } from "../controllers";
import { callReport, testCall, testStart } from "../api";

export const CallSettings: FC<{ on: boolean; onChange: (on: boolean) => void }> = ({ on, onChange }) => {
  const { select, a, b } = useButtons();
  const [testing, setTesting] = useState(false);
  const [report, setReport] = useState({ notice: "", answer: "", buttons: "", start: "", testing: false });
  useEffect(() => {
    const look = () => void callReport().then(setReport).catch(() => {});
    look();
    const timer = setInterval(look, 2000);
    return () => clearInterval(timer);
  }, []);
  return (
    <>
      <ToggleField
        label="Pop up when someone calls you"
        description={
          <>
            Direct and group calls, in the voice overlay's corner. Hold {select} + {a} to answer or {select} + {b} to ignore. Ignoring
            only closes the popup: Discord doesn't let other apps decline a call.
          </>
        }
        checked={on}
        onChange={onChange}
      />
      <ButtonItem
        layout="below"
        disabled={testing}
        onClick={() => {
          setTesting(true);
          testCall().catch(() => {});
          setTimeout(() => setTesting(false), 10000);
        }}
      >
        {testing ? "Coming up. Go back to your game" : "Show a test call in 10 seconds"}
      </ButtonItem>
      <ButtonItem
        layout="below"
        disabled={report.testing}
        description="For when Answer does nothing in Game Mode. Restarts Discord up to 6 times, opens your last conversation in it, and keeps the first way that works. Takes up to 5 minutes. It doesn't call or message anyone."
        onClick={() =>
          testStart()
            .then((res) => !res.ok && toaster.toast({ title: "DeckyCord", body: res.error || "Could not start the test." }))
            .catch(() => {})
        }
      >
        {report.testing ? "Testing Discord…" : "Find a way that works in Game Mode"}
      </ButtonItem>
      {report.start && <Field label={report.testing ? "Test so far" : "Test result"} description={report.start} focusable />}
      <Field label="Last Discord notification" description={report.notice || "None yet"} focusable />
      <Field label="Last answered call, step by step" description={report.answer || "None yet"} focusable />
      <Field label="Buttons during the last call" description={report.buttons || "None yet"} focusable />
    </>
  );
};
