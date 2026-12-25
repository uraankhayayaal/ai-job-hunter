"use client";

import { SettingsAccount } from "@/components/settings-account";
import { SettingsHH } from "@/components/settings-hh";
import { SettingsLLM } from "@/components/settings-llm";
import { SettingsPrefs } from "@/components/settings-prefs";
import { SettingsProfile } from "@/components/settings-profile";

export default function SettingsPage() {
  return (
    <>
      <div className="page-head">
        <h1>Настройки</h1>
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
        <SettingsHH />
        <SettingsLLM />
        <SettingsPrefs />
        <SettingsProfile />
        <SettingsAccount />
      </div>
    </>
  );
}
