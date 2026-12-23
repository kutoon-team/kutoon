// 去字 touch-ups: paint over what is left of the lettering (as many strokes as needed), then apply:
// only the painted area is repaired (smart erase, LaMa, the original pixels back, or a flat colour).
import { erasingName, useAiServices } from "../ai";
import { useEffect, useState, type PointerEvent as RPointerEvent } from "react";
import { post } from "../api";
import type { JobStatus } from "../contract/job_status";
import { useT } from "../i18n";
import type { ChapterApi } from "./chapter";

export type BrushMode = "smart" | "inpaint" | "restore" | "paint";

export interface BrushSettings {
  mode: BrushMode;
  radius: number; // strip px
  color: string;
}

export type Stroke = { points: [number, number][]; radius: number };

export function BrushLayer({
  scale,
  stripEl,
  settings,
  pending,
  onStroke,
}: {
  scale: number;
  stripEl: () => HTMLElement | null;
  settings: BrushSettings;
  /** Strokes painted and not applied yet. */
  pending: Stroke[];
  onStroke: (points: [number, number][]) => void;
}) {
  const [points, setPoints] = useState<[number, number][] | null>(null);
  const [hover, setHover] = useState<[number, number] | null>(null);
  const at = (e: { clientX: number; clientY: number }): [number, number] => {
    const rect = stripEl()!.getBoundingClientRect();
    return [Math.round((e.clientX - rect.left) / scale), Math.round((e.clientY - rect.top) / scale)];
  };
  const down = (e: RPointerEvent) => {
    e.stopPropagation();
    e.preventDefault();
    const line: [number, number][] = [at(e)];
    setPoints([...line]);
    const move = (ev: PointerEvent) => {
      const p = at(ev);
      const last = line[line.length - 1];
      if (Math.hypot(p[0] - last[0], p[1] - last[1]) * scale >= 2) {
        line.push(p);
        setPoints([...line]);
      }
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setPoints(null);
      onStroke(line.slice(0, 5000));
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const width = 2 * settings.radius * scale;
  return (
    <div className="brush-layer" onPointerDown={down} onPointerMove={(e) => setHover(at(e))} onPointerLeave={() => setHover(null)}>
      <svg>
        {pending.map((p, i) => (
          <polyline key={i} points={p.points.map(([x, y]) => `${x * scale},${y * scale}`).join(" ")} strokeWidth={2 * p.radius * scale} className={`stroke-${settings.mode}`} />
        ))}
        {points && (
          <polyline points={points.map(([x, y]) => `${x * scale},${y * scale}`).join(" ")} strokeWidth={width} className={`stroke-${settings.mode}`} />
        )}
        {hover && <circle cx={hover[0] * scale} cy={hover[1] * scale} r={width / 2} className="brush-cursor" />}
      </svg>
    </div>
  );
}

export function BrushBar({
  settings,
  onChange,
  chapter,
  busy,
  pending,
  onApply,
  onClear,
}: {
  settings: BrushSettings;
  onChange: (s: BrushSettings) => void;
  chapter: ChapterApi;
  busy: boolean;
  pending: number;
  onApply: () => void;
  onClear: () => void;
}) {
  const t = useT();
  const ai = useAiServices();
  const noSmart = ai.loaded && !ai.erasing;
  // Smart erase needs an AI redraw service: without one the brush repairs with LaMa instead.
  useEffect(() => {
    if (noSmart && settings.mode === "smart") onChange({ ...settings, mode: "inpaint" });
  }, [noSmart, settings, onChange]);
  const modes: [BrushMode, string, string][] = [
    ["smart", t("智能去字", "Smart erase"), ai.erasing ? t(`用 AI 重画擦掉涂到的字（${erasingName(ai.erasing, t)}）`, `AI redraw erases the letters painted over (${erasingName(ai.erasing, t)})`) : t("未配置 AI 重画：在设置 → 翻译服务里填写 Gemini 或阿里云百炼的 API Key", "No AI redraw service: add a Gemini or Alibaba Model Studio key in Settings")],
    ["inpaint", t("修补", "Repair"), t("整块用 LaMa 重画", "Repaint the area with LaMa")],
    ["restore", t("还原原图", "Original"), t("涂到的地方放回原图", "Put the original pixels back")],
    ["paint", t("填色", "Fill"), t("用一种颜色盖住", "Cover with one colour")],
  ];
  const undoable = chapter.doc?.clean?.undoable ?? 0;
  return (
    <div className="brushbar">
      <b>{t("画笔", "Brush")}</b>
      <div className="seg">
        {modes.map(([m, label, hint]) => (
          <button key={m} className={m === settings.mode ? "on" : ""} disabled={m === "smart" && noSmart} title={hint} onClick={() => onChange({ ...settings, mode: m })}>
            {label}
          </button>
        ))}
      </div>
      {settings.mode === "paint" && <input type="color" value={settings.color} onChange={(e) => onChange({ ...settings, color: e.target.value })} />}
      <span className="muted">{t("大小", "Size")}</span>
      <input type="range" min={3} max={150} value={settings.radius} onChange={(e) => onChange({ ...settings, radius: Number(e.target.value) })} style={{ width: 90 }} />
      <span style={{ width: 26 }}>{settings.radius * 2}</span>
      <span className="muted small">[ ]</span>
      <span className="sep-v" />
      <button className="btn small primary" disabled={!pending || busy || (settings.mode === "smart" && noSmart)} onClick={onApply}>
        {busy ? t("修补中…", "Working…") : t(`应用修补（${pending} 笔）`, `Apply (${pending})`)} <span className="kbd">⏎</span>
      </button>
      <button className="btn small ghost" disabled={!pending || busy} onClick={onClear}>
        {t("清除", "Clear")} <span className="kbd">Esc</span>
      </button>
      <span className="sep-v" />
      <button
        className="btn small ghost"
        disabled={!undoable || busy}
        title={t("撤销上一次修补", "Undo the last touch-up")}
        onClick={async () => {
          await post("/chapters/clean/undo", { path: chapter.path });
          chapter.load();
        }}
      >
        {t(`撤销修补${undoable ? ` (${undoable})` : ""}`, `Undo touch-up${undoable ? ` (${undoable})` : ""}`)}
      </button>
    </div>
  );
}

export function applyStrokes(chapter: ChapterApi, settings: BrushSettings, strokes: Stroke[]): Promise<string | null> {
  return chapter.runJob("clean", () =>
    post<JobStatus>("/chapters/clean/patch", {
      path: chapter.path,
      mode: settings.mode,
      strokes: strokes.slice(0, 200),
      ...(settings.mode === "paint" ? { color: settings.color } : {}),
    }),
  );
}
