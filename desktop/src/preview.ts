// Development only: runs the interface in an ordinary browser (no Tauri shell) against an engine
// behind a local proxy, to look at screens while designing. Opened as
//   http://localhost:1420/?preview=<proxy url>&chapter=<chapter folder>&work=<work folder>
import { mockIPC, mockWindows } from "@tauri-apps/api/mocks";

export function installPreview(): boolean {
  const q = new URLSearchParams(location.search);
  const proxy = q.get("preview");
  if (!proxy) return false;
  (window as unknown as { __KUTOON_ENGINE__: string }).__KUTOON_ENGINE__ = proxy;
  mockWindows("main");
  const settings = {
    language: q.get("lang") ?? "zh",
    draftBackend: "local",
    deepseekBase: "https://api.deepseek.com",
    extractModel: "deepseek-chat",
    polishModel: "deepseek-reasoner",
    geminiModel: "gemini-3.8-flash",
    generativeClean: true,
    appearance: q.get("theme") ?? "light",
    onboarded: q.get("onboarding") === null,
    tier: "",
    exportFormat: "jpg",
    exportQuality: 92,
    exportWatermark: true,
    recent: q.get("work") ? [q.get("work")] : [],
    modelsDir: "",
    sfxProvider: "",
    eraseProvider: "",
    qwenVlModel: "qwen3-vl-plus",
    qwenImageModel: "qwen-image-2.0-pro",
    stylePresets: [],
  };
  mockIPC((cmd) => {
    switch (cmd) {
      case "engine_status":
        return { state: "ready", port: 0, version: "preview" };
      case "settings_get":
        return settings;
      case "secrets_status":
        return { "deepseek-api-key": true, "gemini-api-key": false };
      case "plugin:app|version":
        return "0.1.0";
      case "plugin:event|listen":
        return 0;
      default:
        return null;
    }
  });
  return true;
}
