// What the whole interface shares: the settings, the engine's status, and where the user is.
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { getCurrentWindow, LogicalSize } from "@tauri-apps/api/window";
import { exportPrefs, shell, type EngineStatus, type Settings } from "./api";

const GUIDE = new LogicalSize(980, 640);
const MAIN = new LogicalSize(1280, 820);
const MAIN_MIN = new LogicalSize(960, 600);

async function shapeWindow(onboarded: boolean) {
  try {
    const win = getCurrentWindow();
    await win.unmaximize();
    if (onboarded) {
      await win.setResizable(true);
      await win.setMaximizable(true);
      await win.setMinSize(MAIN_MIN);
      await win.setSize(MAIN);
    } else {
      await win.setMinSize(GUIDE);
      await win.setSize(GUIDE);
      await win.setResizable(false);
      await win.setMaximizable(false);
    }
    await win.center();
    await win.show();
  } catch {
    // Not in the app shell (browser preview).
  }
}

export type Route =
  | { page: "home" }
  | { page: "library" }
  | { page: "editor" }
  | { page: "glossary"; section?: string; style?: string }
  | { page: "sfx" }
  | { page: "settings"; section?: SettingsSection };

export type SettingsSection = "translation" | "models" | "fonts" | "general" | "license" | "about";

interface AppState {
  settings: Settings;
  /** Saves a change (the engine restarts only when it is affected). */
  update: (change: Partial<Settings>) => Promise<void>;
  status: EngineStatus;
  ready: boolean;
  route: Route;
  go: (route: Route) => void;
  /** The open work (its folder) and chapter (its folder), if any. */
  work: string | null;
  chapter: string | null;
  openWork: (path: string) => void;
  openChapter: (path: string, work?: string) => void;
}

const AppContext = createContext<AppState | null>(null);

export function useApp(): AppState {
  const app = useContext(AppContext);
  if (!app) throw new Error("useApp outside AppProvider");
  return app;
}

const RECENT_MAX = 12;

export function AppProvider({ settings: initial, status, children }: { settings: Settings; status: EngineStatus; children: ReactNode }) {
  const [settings, setSettings] = useState(initial);
  const latest = useRef(initial);
  const [route, setRoute] = useState<Route>(() => {
    const page = import.meta.env.DEV ? new URLSearchParams(location.search).get("page") : null;
    const q = new URLSearchParams(location.search);
    return page ? ({ page, section: q.get("section") ?? undefined, style: q.get("style") ?? undefined } as Route) : { page: initial.recent.length ? "library" : "home" };
  });
  const [work, setWork] = useState<string | null>(initial.recent[0] ?? null);
  const [chapter, setChapter] = useState<string | null>(() => (import.meta.env.DEV ? new URLSearchParams(location.search).get("chapter") : null));

  const update = useCallback(async (change: Partial<Settings>) => {
    const next = { ...latest.current, ...change };
    latest.current = next;
    setSettings(next);
    await shell.saveSettings(next);
  }, []);

  const remember = useCallback(
    (path: string) => {
      const recent = [path, ...settings.recent.filter((p) => p !== path)].slice(0, RECENT_MAX);
      if (recent.join("\n") !== settings.recent.join("\n")) update({ recent });
    },
    [settings.recent, update],
  );

  const openWork = useCallback(
    (path: string) => {
      setWork(path);
      setChapter(null);
      remember(path);
      setRoute({ page: "library" });
    },
    [remember],
  );

  const openChapter = useCallback(
    (path: string, inWork?: string) => {
      if (inWork) {
        setWork(inWork);
        remember(inWork);
      }
      setChapter(path);
      setRoute({ page: "editor" });
    },
    [remember],
  );

  // The window: the first-run guide is a small fixed window of its own; the app opens full size
  // once it is done or skipped. The window starts hidden and appears in its final size.
  useEffect(() => {
    shapeWindow(settings.onboarded);
  }, [settings.onboarded]);

  // Exports anywhere in the app use the user's export settings.
  useEffect(() => {
    exportPrefs.format = settings.exportFormat;
    exportPrefs.quality = settings.exportQuality;
    exportPrefs.watermark = settings.exportWatermark ?? true;
  }, [settings.exportFormat, settings.exportQuality, settings.exportWatermark]);

  // Appearance: follow the system unless the user picked one.
  useEffect(() => {
    const root = document.documentElement;
    if (settings.appearance === "system") delete root.dataset.theme;
    else root.dataset.theme = settings.appearance;
  }, [settings.appearance]);

  const value: AppState = {
    settings,
    update,
    status,
    ready: status.state === "ready",
    route,
    go: setRoute,
    work,
    chapter,
    openWork,
    openChapter,
  };
  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}
