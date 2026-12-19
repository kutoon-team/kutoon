import { useEffect, useState, type ReactNode } from "react";
import { shell, type EngineStatus, type Settings } from "./api";
import { LanguageProvider, useT, type Language } from "./i18n";
import { Editor } from "./pages/Editor";
import { Glossary } from "./pages/Glossary";
import { Home } from "./pages/Home";
import { Library } from "./pages/Library";
import { Onboarding } from "./pages/Onboarding";
import { SettingsPage } from "./pages/Settings";
import { SfxDictionary } from "./pages/SfxDictionary";
import { AppProvider, useApp, type Route } from "./state";
import { Icon, ToastProvider } from "./ui";
import "./styles.css";

function RailButton({ page, icon, label, disabled }: { page: Route["page"]; icon: string; label: string; disabled?: boolean }) {
  const { route, go } = useApp();
  return (
    <button className={route.page === page ? "on" : ""} disabled={disabled} onClick={() => go({ page } as Route)} title={label}>
      <Icon name={icon} />
      {label}
    </button>
  );
}

function EngineDot() {
  const t = useT();
  const { status, go } = useApp();
  const title =
    status.state === "ready"
      ? t(`引擎就绪 · ${status.version}`, `Engine ready · ${status.version}`)
      : status.state === "starting"
        ? t("引擎启动中…", "Engine starting…")
        : t("引擎出错：", "Engine error: ") + status.message;
  return <button className={`engine-dot ${status.state}`} title={title} onClick={() => go({ page: "settings", section: "about" })} />;
}

function EngineFailed() {
  const t = useT();
  const { status } = useApp();
  if (status.state !== "failed") return null;
  return (
    <div className="banner">
      <div className="grow">
        <b>{t("引擎停止了", "The engine stopped")}</b>
        <div className="small selectable">{status.message}</div>
      </div>
      <button className="btn small primary" onClick={() => shell.restart()}>
        {t("重启引擎", "Restart engine")}
      </button>
    </div>
  );
}

function Shell() {
  const t = useT();
  const { route, settings, chapter, work } = useApp();
  if (!settings.onboarded) return <Onboarding />;
  let page: ReactNode;
  switch (route.page) {
    case "home":
      page = <Home />;
      break;
    case "library":
      page = <Library />;
      break;
    case "editor":
      page = <Editor />;
      break;
    case "glossary":
      page = <Glossary />;
      break;
    case "sfx":
      page = <SfxDictionary />;
      break;
    case "settings":
      page = <SettingsPage section={route.section ?? "translation"} />;
      break;
  }
  return (
    <div className="app">
      <nav className="rail">
        <RailButton page="home" icon="home" label={t("开始", "Start")} />
        <RailButton page="library" icon="works" label={t("作品", "Work")} disabled={!work} />
        <RailButton page="editor" icon="edit" label={t("编辑", "Edit")} disabled={!chapter} />
        <RailButton page="glossary" icon="book" label={t("术语", "Glossary")} disabled={!work} />
        <RailButton page="sfx" icon="wave" label={t("拟声", "SFX")} />
        <div className="grow" />
        <EngineDot />
        <RailButton page="settings" icon="gear" label={t("设置", "Settings")} />
      </nav>
      <main className="main">
        <EngineFailed />
        {page}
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
    <AppProvider settings={settings} status={status}>
      <Localized />
    </AppProvider>
  );
}

function Localized() {
  const { settings } = useApp();
  return (
    <LanguageProvider language={settings.language as Language}>
      <ToastProvider>
        <Shell />
      </ToastProvider>
    </LanguageProvider>
  );
}
