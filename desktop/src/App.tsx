import { useEffect, useState } from "react";
import { shell, type EngineStatus, type Settings } from "./api";
import { LanguageProvider, useT, type Language } from "./i18n";
import { Library } from "./pages/Library";
import { SettingsPage } from "./pages/Settings";
import "./styles.css";

type Page = "library" | "settings";

function EngineBadge({ status }: { status: EngineStatus }) {
  const t = useT();
  const label = status.state === "ready" ? t("engineReady") : status.state === "starting" ? t("engineStarting") : t("engineFailed");
  return (
    <div className={`engine engine-${status.state}`} title={status.state === "failed" ? status.message : undefined}>
      <span className="dot" />
      <span>{label}</span>
      {status.state === "failed" && (
        <button className="link" onClick={() => shell.restart()}>
          {t("restartEngine")}
        </button>
      )}
    </div>
  );
}

function Shell({ status, settings, onSettings }: { status: EngineStatus; settings: Settings; onSettings: (s: Settings) => void }) {
  const t = useT();
  const [page, setPage] = useState<Page>("library");
  return (
    <div className="app">
      <nav className="sidebar">
        <div className="brand">{t("appName")}</div>
        <button className={page === "library" ? "nav active" : "nav"} onClick={() => setPage("library")}>
          {t("library")}
        </button>
        <button className={page === "settings" ? "nav active" : "nav"} onClick={() => setPage("settings")}>
          {t("settings")}
        </button>
        <div className="spacer" />
        <EngineBadge status={status} />
      </nav>
      <main className="content">
        {status.state === "failed" && <div className="banner error">{status.message}</div>}
        {page === "library" ? <Library ready={status.state === "ready"} /> : <SettingsPage ready={status.state === "ready"} settings={settings} onSettings={onSettings} />}
      </main>
    </div>
  );
}

export default function App() {
  const [status, setStatus] = useState<EngineStatus>({ state: "starting" });
  const [settings, setSettings] = useState<Settings | null>(null);
  useEffect(() => {
    shell.status().then(setStatus);
    shell.settings().then(setSettings);
    const off = shell.onStatus(setStatus);
    return () => {
      off.then((f) => f());
    };
  }, []);
  if (!settings) return null;
  return (
    <LanguageProvider language={settings.language as Language}>
      <Shell status={status} settings={settings} onSettings={setSettings} />
    </LanguageProvider>
  );
}
