import { FC, useEffect, useState } from "react";
import { ButtonItem, Field, ToggleField } from "@decky/ui";
import { useButtons } from "../controllers";
import { callReport, testCall } from "../api";

export const CallSettings: FC<{ on: boolean; onChange: (on: boolean) => void }> = ({ on, onChange }) => {
  const { select, a, b } = useButtons();
  const [testing, setTesting] = useState(false);
  const [report, setReport] = useState({ notice: "", answer: "", buttons: "" });
  useEffect(() => {
    callReport().then(setReport).catch(() => {});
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
      <Field label="Last Discord notification" description={report.notice || "None yet"} focusable />
      <Field label="Last answered call, step by step" description={report.answer || "None yet"} focusable />
      <Field label="Buttons during the last call" description={report.buttons || "None yet"} focusable />
    </>
  );
};
