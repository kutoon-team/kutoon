// The online AI services the app can use (reading pictures, AI redraw for erasing): which ones have a
// key, and which one each feature uses. The chosen service when it has a key, else the first one that
// has (Gemini, then Qwen): the engine picks the same way (llm/online.py).
import { useEffect, useState } from "react";
import { shell } from "./api";
import type { T } from "./i18n";
import { useApp } from "./state";

export type Provider = "gemini" | "qwen";
export const PROVIDERS: Provider[] = ["gemini", "qwen"];
export const KEY_OF: Record<Provider, string> = { gemini: "gemini-api-key", qwen: "dashscope-api-key" };

let cache: Record<string, boolean> | null = null;
const listeners = new Set<(s: Record<string, boolean>) => void>();

/** Read which keys are set again (after one is saved or removed). */
export async function reloadSecrets(): Promise<void> {
  cache = await shell.secrets();
  listeners.forEach((l) => l(cache!));
}

export function useAiServices() {
  const { settings } = useApp();
  const [secrets, setSecrets] = useState(cache);
  useEffect(() => {
    listeners.add(setSecrets);
    if (!cache) reloadSecrets().catch(() => undefined);
    return () => void listeners.delete(setSecrets);
  }, []);
  const has: Record<Provider, boolean> = { gemini: !!secrets?.[KEY_OF.gemini], qwen: !!secrets?.[KEY_OF.qwen] };
  const pick = (wanted: string): Provider | null => (wanted === "gemini" || wanted === "qwen") && has[wanted] ? wanted : (PROVIDERS.find((p) => has[p]) ?? null);
  return { loaded: secrets !== null, has, seeing: pick(settings.sfxProvider), erasing: pick(settings.eraseProvider) };
}

/** The service that reads one region from the picture: the one chosen for it (when it has a key),
 * else the settings' one. As the engine picks (review/service.py `reader_for`). */
export function readerOf(r: { translateFrom?: string | null }, ai: { has: Record<Provider, boolean>; seeing: Provider | null }): Provider | null {
  const chosen = r.translateFrom === "gemini" || r.translateFrom === "qwen" ? r.translateFrom : null;
  return chosen && ai.has[chosen] ? chosen : ai.seeing;
}

/** The service reading pictures (SFX, handwriting). */
export const seeingName = (p: Provider, t: T) => (p === "qwen" ? t("千问", "Qwen") : "Gemini");
/** The service redrawing to erase. */
export const erasingName = (p: Provider, t: T) => (p === "qwen" ? t("千问图像编辑", "Qwen image edit") : "Nano Banana");
