// A work's style sheet as the interface handles it (the engine letters with it: typeset/styles.py).
import { useCallback, useEffect, useState } from "react";
import { post, type EngineError } from "../api";
import type { LetterStyle, LetteringRules, TypesetDefaults, WorkSettingsState } from "../contract/work_settings_state";
import type { Region } from "../editor/chapter";

export type { LetterStyle, LetteringRules };

const style = (id: string, name: string, extra: Partial<LetterStyle> = {}): LetterStyle => ({
  id,
  name,
  font: null,
  sizeMode: "auto",
  sizeMax: null,
  sizeMin: null,
  sizeFixed: null,
  color: null,
  strokeColor: null,
  strokeWidth: null,
  lineSpacing: null,
  align: null,
  artMode: "auto",
  arts: null,
  jitter: null,
  ...extra,
});

/** The built-in sheet (same as the engine's): letters exactly as before styles existed. */
export const BUILTIN: LetterStyle[] = [
  style("dialogue", "对白"),
  style("thought", "心理", { font: "STYuanti-SC-Regular" }),
  style("shout", "喊叫", { font: "PingFangSC-Semibold", sizeMax: 0.08 }),
  style("caption", "旁白"),
  style("small", "框外小字", { sizeMode: "fixed", sizeFixed: 0.034 }),
  style("note", "译注", { sizeMode: "fixed", sizeFixed: 0.024 }),
  style("sfx", "动作拟声词"),
  style("sfx-soft", "轻声拟声词"),
];

export const DEFAULT_RULES: LetteringRules = {
  ellipsis: "auto",
  marks: "half",
  quotes: "keep",
  tilde: "keep",
  period: "keep",
  dialogueStyle: "dialogue",
  captionStyle: "caption",
  sfxStyle: "sfx",
  sfxSoftStyle: "sfx-soft",
};

/** The faces the engine uses when a style names none. */
export const BUILTIN_FONTS = { dialogue: "PingFangSC-Regular", sfx: "STKaitiSC-Black", sfxSoft: "HanziPenSC-W5" };

export const isSfxStyle = (s: LetterStyle) => s.id.startsWith("sfx") || s.artMode === "fixed" || !!s.arts;

export function sheetOf(d: TypesetDefaults | null | undefined): LetterStyle[] {
  return d?.styles?.length ? d.styles : BUILTIN;
}

export function rulesOf(d: TypesetDefaults | null | undefined): LetteringRules {
  return { ...DEFAULT_RULES, ...(d?.rules ?? {}) };
}

// As the engine: only SFX regions (a suggested one letters as its kind until confirmed).
const isSfx = (r: Region) => r.kind === "sfx";

/** The style a region letters with (its own, else its kind's default). */
export function styleIdOf(d: TypesetDefaults | null | undefined, r: Region): string {
  const sheet = sheetOf(d);
  if (r.style && sheet.some((s) => s.id === r.style)) return r.style;
  const rules = rulesOf(d);
  return isSfx(r) ? rules.sfxStyle : r.kind === "bubble" ? rules.dialogueStyle : rules.captionStyle;
}

/** One line describing a style's size rule ("自动 ≤ 6.0%" / "固定 3.4%"). */
export function sizeSummary(s: LetterStyle, width = 1000): string {
  if (s.sizeMode === "fixed" && s.sizeFixed) return `固定 ${Math.round(s.sizeFixed * width)} px`;
  if (s.id.startsWith("sfx")) return "跟随原字";
  return s.sizeMax ? `自动 ≤ ${(s.sizeMax * 100).toFixed(1)}%` : "自动";
}

export const STYLE_COLORS: Record<string, string> = {
  dialogue: "#1c7ed6",
  thought: "#5c7cfa",
  shout: "#c92a2a",
  caption: "#7048e8",
  small: "#2b8a3e",
  note: "#868e96",
  sfx: "#e8590c",
  "sfx-soft": "#d6336c",
};
export const colorOf = (id: string) => STYLE_COLORS[id] ?? "#495057";

/** Built-in looks (the Mac app's font combinations), as sheets. */
export const PRESETS: { id: string; title: string; detail: string; fonts: [string, string, string] }[] = [
  { id: "standard", title: "汉化常用", detail: "对白 苹方 · 动作拟声 楷体特粗 · 轻声 悠哉", fonts: ["PingFangSC-Regular", "STKaitiSC-Black", "Yozai-Medium"] },
  { id: "weibei", title: "魏碑拟声词", detail: "对白 苹方 · 动作拟声 魏碑 · 轻声 手札体", fonts: ["PingFangSC-Regular", "WeibeiSC-Bold", "HannotateSC-W7"] },
  { id: "round", title: "圆润柔和", detail: "对白 圆体 · 拟声 圆体粗（恋爱向）", fonts: ["STYuanti-SC-Regular", "STYuanti-SC-Bold", "STYuanti-SC-Regular"] },
  { id: "bold", title: "醒目粗黑", detail: "对白 兰亭黑中黑 · 拟声 兰亭黑特黑", fonts: ["FZLTZHK--GBK1-0", "FZLTTHK--GBK1-0", "FZLTZHK--GBK1-0"] },
  { id: "hand", title: "手写感", detail: "对白 手札体 · 拟声 翩翩体", fonts: ["HannotateSC-W5", "HanziPenSC-W5", "HannotateSC-W5"] },
];

export function presetSheet(fonts: [string, string, string]): LetterStyle[] {
  return BUILTIN.map((s) =>
    s.id === "dialogue" || s.id === "caption"
      ? { ...s, font: fonts[0] }
      : s.id === "sfx"
        ? { ...s, font: fonts[1] }
        : s.id === "sfx-soft"
          ? { ...s, font: fonts[2], artMode: "fixed" as const }
          : s,
  );
}

/** The work's settings (styles, rules, languages) for any chapter of it, saved as they change. */
export function useWorkSettings(anchor: string | null) {
  const [state, setState] = useState<WorkSettingsState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    if (anchor) post<WorkSettingsState>("/series/settings", { path: anchor }).then(setState, (e: EngineError) => setError(e.message));
  }, [anchor]);
  useEffect(load, [load]);
  const defaults = state?.settings.typesetDefaults ?? null;
  const save = useCallback(
    async (change: Partial<TypesetDefaults>) => {
      if (!anchor || !state) return;
      const next = { ...state.settings.typesetDefaults, ...change };
      try {
        setState(await post<WorkSettingsState>("/series/typeset-defaults/edit", { path: anchor, baseRevision: state.settings.revision, typesetDefaults: next }));
        setError(null);
      } catch (e) {
        setError((e as EngineError).message);
        load();
      }
    },
    [anchor, state, load],
  );
  const saveStyles = (styles: LetterStyle[]) => save({ styles });
  const saveWork = async (sourceLanguage: string, targetLanguage: string, workflow?: "ai" | "manual") => {
    if (!anchor || !state) return;
    try {
      setState(await post<WorkSettingsState>("/series/settings/edit", { path: anchor, baseRevision: state.settings.revision, sourceLanguage, targetLanguage, workflow }));
    } catch (e) {
      setError((e as EngineError).message);
      load();
    }
  };
  const saveWorkflow = async (workflow: "ai" | "manual") => {
    if (!anchor || !state) return;
    const s = state.settings;
    try {
      setState(await post<WorkSettingsState>("/series/settings/edit", { path: anchor, baseRevision: s.revision, sourceLanguage: s.sourceLanguage, targetLanguage: s.targetLanguage, workflow }));
    } catch (e) {
      setError((e as EngineError).message);
      load();
    }
  };
  const saveRules = (rules: LetteringRules) => save({ rules });
  return { state, defaults, sheet: sheetOf(defaults), rules: rulesOf(defaults), save, saveStyles, saveRules, saveWorkflow, saveWork, error, load };
}
