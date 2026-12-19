// The engine, reached through the shell's `engine://` scheme (the shell adds the token and
// forwards to the local engine). On Windows, custom schemes are served as http://<scheme>.localhost.
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import type { ExportStarted } from "./contract/export_started";
import type { FontsState } from "./contract/fonts_state";
import type { HardwareState } from "./contract/hardware_state";
import type { JobStatus } from "./contract/job_status";
import type { ComponentInfo, ModelsState } from "./contract/models_state";
import type { SeriesState } from "./contract/series_state";

export const WINDOWS = navigator.userAgent.includes("Windows");
export const ENGINE: string =
  (window as unknown as { __KUTOON_ENGINE__?: string }).__KUTOON_ENGINE__ ?? (WINDOWS ? "http://engine.localhost" : "engine://localhost");

export class EngineError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
  ) {
    super(message);
  }
}

async function request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const response = await fetch(ENGINE + path, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  const data = text ? JSON.parse(text) : undefined;
  if (!response.ok) {
    const error = data?.error ?? {};
    throw new EngineError(error.message ?? `HTTP ${response.status}`, response.status, error.code ?? "unknown");
  }
  return data as T;
}

export const get = <T>(path: string) => request<T>("GET", path);
export const post = <T>(path: string, body: unknown) => request<T>("POST", path, body);

/** A job's progress until it ends (polled: the shell's scheme answers whole responses). */
export async function follow(job: JobStatus, onProgress?: (job: JobStatus) => void): Promise<JobStatus> {
  let current = job;
  while (current.state === "queued" || current.state === "running") {
    onProgress?.(current);
    await new Promise((r) => setTimeout(r, 400));
    current = await get<JobStatus>(`/jobs/${current.id}`);
  }
  onProgress?.(current);
  return current;
}

/** Fields the engine always sends (defaults in its schema make them optional in the contract). */
export type Component = Required<Omit<ComponentInfo, "location">> & { location?: string | null };
export interface Models {
  models: Component[];
  runtime: Component | null;
  folder: string;
}
function component(c: ComponentInfo): Component {
  return { state: "none", linked: false, source: "", files: [], needsRuntime: false, ...c } as Component;
}
function normalizeModels(m: ModelsState): Models {
  return { models: m.models.map(component), runtime: m.runtime ? component(m.runtime) : null, folder: m.folder ?? "" };
}

/** A slice (or a band of it) lettered by the engine, as an image blob. */
export async function renderSlice(path: string, index: number, extra?: { rows?: [number, number]; regions?: unknown[] }): Promise<Blob> {
  const response = await fetch(ENGINE + "/chapters/render", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ path, index, ...extra }),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new EngineError(data?.error?.message ?? `HTTP ${response.status}`, response.status, data?.error?.code ?? "unknown");
  }
  return response.blob();
}

export const api = {
  hardware: () => get<HardwareState>("/system/hardware"),
  models: () => get<ModelsState>("/models").then(normalizeModels),
  attachModel: (id: string, paths: string[], mode: "import" | "link") => post<JobStatus>("/models/attach", { id, paths, mode }),
  scanModels: (folder: string, mode: "import" | "link") => post<JobStatus>("/models/scan", { folder, mode }),
  removeModel: (id: string) => post<ModelsState>("/models/remove", { id }).then(normalizeModels),
  fonts: () => get<FontsState>("/fonts"),
  importFonts: (paths: string[]) => post<FontsState>("/fonts/import", { paths }),
  removeFont: (name: string) => post<FontsState>("/fonts/remove", { name }),
  series: (path: string) => post<SeriesState>("/series/chapters", { path }),
  exportChapter: (path: string, format = "jpg", quality = 92) => post<ExportStarted>("/chapters/export", { path, format, quality }),
  /** URL of one slice's original or clean image (an <img> source). */
  imageUrl: (path: string, index: number, kind: "original" | "clean" = "original", version = 0) =>
    `${ENGINE}/chapters/image?path=${encodeURIComponent(path)}&index=${index}&kind=${kind}&v=${version}`,
};

// -- the shell ------------------------------------------------------------------------------

export type EngineStatus =
  | { state: "starting" }
  | { state: "ready"; port: number; version: string }
  | { state: "failed"; message: string };

export interface Settings {
  language: "zh" | "en";
  draftBackend: "local" | "none";
  deepseekBase: string;
  extractModel: string;
  polishModel: string;
  geminiModel: string;
  generativeClean: boolean;
  appearance: "system" | "light" | "dark";
  onboarded: boolean;
  tier: "" | "high" | "standard" | "light";
  exportFormat: "jpg" | "png" | "webp";
  exportQuality: number;
  recent: string[];
  modelsDir: string;
}

export const shell = {
  status: () => invoke<EngineStatus>("engine_status"),
  onStatus: (handler: (status: EngineStatus) => void) => listen<EngineStatus>("engine-status", (e) => handler(e.payload)),
  restart: () => invoke<void>("engine_restart"),
  settings: () => invoke<Settings>("settings_get"),
  saveSettings: (value: Settings) => invoke<void>("settings_set", { value }),
  secrets: () => invoke<Record<string, boolean>>("secrets_status"),
  setSecret: (name: string, value: string) => invoke<void>("secret_set", { name, value }),
};
