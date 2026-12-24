import { erasingName, readerOf, seeingName, useAiServices } from "../ai";
import { useCallback, useEffect, useMemo, useState } from "react";
import { keys, post } from "../api";
import type { JobStatus } from "../contract/job_status";
import { applyStrokes, BrushBar, BrushLayer, type BrushSettings, type Stroke } from "../editor/Brush";
import { Canvas, type LiveEdit, type Tool, type View } from "../editor/Canvas";
import { FindReplace } from "../editor/FindReplace";
import { WorkSetup } from "./WorkSetup";
import { currentStepOf, stepDone, STEPS, STOPPED, stepsOf, useChapter, type ChapterApi, type Region, type Step, type Workflow } from "../editor/chapter";
import { colorOf, styleIdOf, useWorkSettings, type LetterStyle } from "../styles/sheet";
import { Inspector, RegionList, ReviewInspector } from "../editor/Panels";
import { useT, type T } from "../i18n";
import { useApp } from "../state";
import { Bar, basename, Icon, Modal, percent, Topbar, useToast } from "../ui";

type ViewMode = View | "split";

function stepName(step: Step, t: T): string {
  return { detect: t("检测", "Detect"), review: t("审查", "Review"), ocr: t("识别", "OCR"), glossary: t("术语", "Glossary"), draft: t("初译", "Draft"), polish: t("润色", "Polish"), clean: t("去字", "Clean"), export: t("导出", "Export") }[step];
}

function primaryLabel(step: Step | undefined, t: T): string {
  if (!step) return t("再次导出", "Export again");
  return { detect: t("检测", "Detect"), review: t("完成审查", "Finish review"), ocr: t("识别", "Read text"), glossary: t("提取术语", "Extract terms"), draft: t("初译", "Draft"), polish: t("润色", "Polish"), clean: t("去字", "Clean"), export: t("导出", "Export") }[step];
}

/** What running a finished step again replaces. */
function rerunNote(step: Step, t: T): string {
  return {
    detect: t("会重新检测选框：你没动过的自动选框会被替换，改过和画的框保留。", "Boxes are detected again: the untouched automatic ones are replaced."),
    review: t("会重新完成审查。", "The review is completed again."),
    ocr: t("会重新识别原文：你手改过的原文保留，其余会被替换。", "The source is read again; what you corrected stays."),
    clean: t("会重新给整话去字：现在的去字结果和画笔修补都会被替换。", "The whole chapter is erased again: the current result and brush touch-ups are replaced."),
    glossary: t("会重新提取术语：已有和你改过的术语保留，只补充新的。", "Terms are extracted again; existing ones stay."),
    draft: t("会重新初译：你手改过的初译保留，其余会被替换。", "Drafted again; what you corrected stays."),
    polish: t("会重新润色：你手改过的译文保留，其余会被替换。", "Polished again; what you corrected stays."),
    export: t("会重新导出这一话。", "Exported again."),
  }[step];
}

function Stepper({ steps, now, done, onPick }: { steps: Step[]; now: number; done: boolean[]; onPick: (i: number) => void }) {
  const t = useT();
  return (
    <div className="stepper">
      {steps.map((step) => stepName(step, t)).map((s, i) => (
        <button key={s} className={`step ${done[i] && i !== now ? "done" : i === now ? "now" : ""}`} onClick={() => onPick(i)} title={done[i] ? t(`重新${s}`, `Run ${s} again`) : s}>
          <span className="n">{done[i] && i !== now ? "✓" : i + 1}</span>
          {s}
        </button>
      ))}
    </div>
  );
}

function RegionMenu({
  x,
  y,
  region,
  onKind,
  onDelete,
  onRedo,
  onSpread,
  canTranslate,
  translateNote,
  onErase,
  canErase,
  eraseNote,
  erased,
  manual,
  styles,
  currentStyle,
  onStyle,
  onUpright,
  busy,
  onClose,
}: {
  x: number;
  y: number;
  region: Region | null;
  onKind: (k: Region["kind"]) => void;
  onDelete: () => void;
  onRedo: (what: "translate" | "polish" | "look") => void;
  /** An SFX drawn in several places: one box per place (按原图位置重复). */
  onSpread: () => void;
  canTranslate: boolean;
  /** Why translating is not possible yet (no OCR, no terms, content check). */
  translateNote?: string | null;
  onErase: (how: "auto" | "nano_banana" | "restore") => void;
  canErase: boolean;
  eraseNote?: string | null;
  erased: boolean;
  /** Translated by hand: no AI translation entries. */
  manual?: boolean;
  styles: LetterStyle[];
  currentStyle: string;
  onStyle: (id: string) => void;
  onUpright: () => void;
  /** A job runs on this chapter: what is clicked now waits for it. */
  busy?: string | null;
  onClose: () => void;
}) {
  const t = useT();
  const ai = useAiServices();
  const [sub, setSub] = useState(false);
  useEffect(() => {
    const close = () => onClose();
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("mousedown", close);
    window.addEventListener("keydown", key);
    window.addEventListener("blur", close);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("keydown", key);
      window.removeEventListener("blur", close);
    };
  }, [onClose]);
  if (!region) return null;
  const reader = readerOf(region, ai);
  const act = (f: () => void) => () => {
    f();
    onClose();
  };
  const kinds: [Region["kind"], string, string][] = [
    ["bubble", t("改成对白", "Make it dialogue"), "1"],
    ["text", t("改成旁白", "Make it a caption"), "2"],
    ["sfx", t("改成拟声词", "Make it SFX"), "3"],
  ];
  return (
    <div className="ctx-menu" style={{ left: Math.min(x, window.innerWidth - 220), top: Math.min(y, window.innerHeight - 380) }} onMouseDown={(e) => e.stopPropagation()}>
      {busy && <div className="ctx-note">{busy}</div>}
      {!manual && (
        <>
          {!busy && translateNote && <div className="ctx-note">{translateNote}</div>}
          <button disabled={!canTranslate || !region.sourceText} title={!region.sourceText ? t("还没有原文：先识别或在右侧填写", "No source text yet") : undefined} onClick={act(() => onRedo("translate"))}>
            <span>{region.kind === "sfx" ? t("按原文重译（初译 + 润色）", "Translate the source again (draft + polish)") : t("重新翻译（初译 + 润色）", "Translate again (draft + polish)")}</span>
          </button>
          {region.kind === "sfx" && (
            <button disabled={!canTranslate || !reader} title={ai.loaded && !reader ? t("未配置看图服务：在设置 → 翻译服务里填写 Gemini 或阿里云百炼的 API Key", "No picture-reading service: add a Gemini or Alibaba Model Studio key in Settings") : undefined} onClick={act(() => onRedo("look"))}>
              <span>{reader ? t(`看图重译（${seeingName(reader, t)}）`, `Read the picture and translate again (${seeingName(reader, t)})`) : t("看图重译（未配置）", "Read the picture and translate again (not set up)")}</span>
            </button>
          )}
          {region.kind === "sfx" && (
            <button
              disabled={!canTranslate || !ai.has.gemini}
              title={ai.has.gemini ? t("同一个拟声词画了好几处时：用 Gemini 找出每一处，拆成多个框，各排一份译文", "Drawn in several places: one box per place") : t("需要 Gemini 的 API Key（千问目前标不准位置）", "Needs a Gemini API key")}
              onClick={act(onSpread)}
            >
              <span>{t("按原图位置重复", "Repeat where drawn")}</span>
            </button>
          )}
          {/* An SFX with nothing read is still polished: DeepSeek infers it from the scene. */}
          <button disabled={!canTranslate || (!region.sourceText && region.kind !== "sfx")} onClick={act(() => onRedo("polish"))}>
            <span>{region.kind === "sfx" ? t("重新润色", "Polish again") : t("只重新润色", "Polish again only")}</span>
          </button>
          <div className="sep" />
        </>
      )}
      <div className="sub" onMouseEnter={() => setSub(true)} onMouseLeave={() => setSub(false)}>
        <button className={sub ? "open" : ""}>
          <span>{t("样式", "Style")}</span>
          <span>▸</span>
        </button>
        {sub && (
          <div className="ctx-menu submenu">
            {styles
              .filter((s) => (region.kind === "sfx") === s.id.startsWith("sfx") || s.id === currentStyle)
              .map((s) => (
                <button key={s.id} onClick={act(() => onStyle(s.id))}>
                  <span className="row">
                    <span className="dot" style={{ background: colorOf(s.id) }} /> {s.name}
                  </span>
                  <span>{s.id === currentStyle ? "✓" : ""}</span>
                </button>
              ))}
          </div>
        )}
      </div>
      {region.quad && (
        <button onClick={act(onUpright)}>
          <span>{t("摆正选框", "Make the box upright")}</span>
        </button>
      )}
      {!busy && eraseNote && <div className="ctx-note">{eraseNote}</div>}
      <button disabled={!canErase} onClick={act(() => onErase("auto"))}>
        <span>{t("只去字（默认方式）", "Erase only (default)")}</span>
      </button>
      <button disabled={!canErase || !ai.erasing} title={ai.loaded && !ai.erasing ? t("未配置 AI 重画：在设置 → 翻译服务里填写 Gemini 或阿里云百炼的 API Key", "No AI redraw service: add a Gemini or Alibaba Model Studio key in Settings") : undefined} onClick={act(() => onErase("nano_banana"))}>
        <span>{ai.erasing ? t(`只去字（${erasingName(ai.erasing, t)}）`, `Erase only (${erasingName(ai.erasing, t)})`) : t("只去字（AI 重画，未配置）", "Erase only (AI redraw, not set up)")}</span>
      </button>
      <button disabled={!canErase || !erased} onClick={act(() => onErase("restore"))}>
        <span>{t("这个框还原为原图", "Back to the original")}</span>
      </button>
      <div className="sep" />
      {kinds.map(([k, label, key]) => (
        <button key={k} disabled={region.kind === k} onClick={act(() => onKind(k))}>
          <span>{label}</span>
          <span className="kbd">{key}</span>
        </button>
      ))}
      <div className="sep" />
      <button className="danger" onClick={act(onDelete)}>
        <span>{t("删除这个框", "Delete this box")}</span>
        <span className="kbd">⌫</span>
      </button>
    </div>
  );
}

function StatusBar({ chapter }: { chapter: ChapterApi }) {
  const t = useT();
  const { status } = useApp();
  const r = chapter.running;
  // By name, not by position: the steps' order changes (去字 moved after 识别).
  const label = r ? (STEPS.includes(r.step as Step) ? stepName(r.step as Step, t) : t("处理", "Working")) : "";
  return (
    <div className="status">
      <span className={status.state === "ready" ? "" : "err"}>● {status.state === "ready" ? t("引擎就绪", "Engine ready") : status.state === "starting" ? t("引擎启动中", "Engine starting") : t("引擎出错", "Engine error")}</span>
      {r ? (
        <>
          <span>
            {chapter.stopping ? t(`正在停止${label}：做完手上这一个就停`, `Stopping ${label} after the current item`) : t(`${label}中`, `${label}…`)}
            {r.job?.total ? ` · ${r.job.done} / ${r.job.total}` : ""}
            {chapter.queued > 0 ? t(` · 还有 ${chapter.queued} 个操作排队`, ` · ${chapter.queued} waiting`) : ""}
          </span>
          <Bar value={percent(r.job)} />
          <span className="muted">{t("任务进行时可以继续编辑", "You can keep editing meanwhile")}</span>
        </>
      ) : (
        <span>{t("没有进行中的任务", "No task running")}</span>
      )}
      <span className="grow" />
      {chapter.layout && (
        <span>
          {t(`${chapter.layout.slices.length} 张 · 宽 ${chapter.layout.width}`, `${chapter.layout.slices.length} pages · width ${chapter.layout.width}`)}
        </span>
      )}
    </div>
  );
}

export function Editor() {
  const t = useT();
  const toast = useToast();
  const { chapter: path, work, go, settings } = useApp();
  const chapter = useChapter(path!);
  const sheetWork = useWorkSettings(path ?? null);
  const { layout, regions, doc, summary } = chapter;
  const dev = import.meta.env.DEV ? new URLSearchParams(location.search) : null;
  const [selected, setSelected] = useState<string | null>(null);
  const [mode, setMode] = useState<ViewMode | null>((dev?.get("view") as ViewMode | null) ?? null);
  useEffect(() => {
    const n = Number(dev?.get("select"));
    if (n && regions[n - 1] && !selected) setSelected(regions[n - 1].id);
  }, [regions.length]); // eslint-disable-line react-hooks/exhaustive-deps
  const [zoom, setZoom] = useState<number | "fit">("fit");
  const [peek, setPeek] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [tool, setTool] = useState<Tool>("select");
  const [finding, setFinding] = useState(false);
  const [liveEdit, setLiveEdit] = useState<LiveEdit | null>(null);
  // Once saved, typed words are the region's own: forget them (they would mask a later change).
  useEffect(() => setLiveEdit(null), [doc?.revision]);
  const [menu, setMenu] = useState<{ id: string; x: number; y: number } | null>(null);
  const [brush, setBrush] = useState<BrushSettings>({ mode: "smart", radius: 20, color: "#FFFFFF" });
  const [rerun, setRerun] = useState<number | null>(null);
  const [strokes, setStrokes] = useState<Stroke[]>([]);
  useEffect(() => setStrokes([]), [path]); // painted marks belong to their chapter
  const applyBrush = useCallback(async () => {
    if (!strokes.length) return;
    const error = await applyStrokes(chapter, brush, strokes);
    if (error) toast({ text: t("修补失败", "Touch-up failed"), detail: error, error: true });
    else setStrokes([]);
  }, [strokes, chapter, brush, toast, t]);

  const workflow: Workflow = sheetWork.state?.settings.workflow ?? "ai";
  const steps = stepsOf(workflow);
  const now = currentStepOf(workflow, summary, doc, settings.draftBackend === "none");
  // Each step's own state: a chapter done in the old order (去字 last) shows its later steps done.
  const done = steps.map((s) => stepDone(s, summary, doc, settings.draftBackend === "none"));
  const reviewing = !!doc?.detection && !doc?.reviewedAt;
  const hasClean = !!doc?.clean;
  // Nothing waits for AI: the translated page is shown (lettered over the original) before any 去字.
  const viewMode: ViewMode = mode ?? (reviewing || !doc?.detection ? "original" : hasClean || regions.some((r) => r.translation) ? "translated" : "original");
  const views: View[] = viewMode === "split" ? ["original", "translated"] : [viewMode];
  const numbers = useMemo(() => new Map(regions.map((r, i) => [r.id, i + 1])), [regions]);
  const index = regions.findIndex((r) => r.id === selected);
  const region = index >= 0 ? regions[index] : null;
  const cleanVersion = doc?.clean ? `${doc.clean.ranAt}:${doc.clean.patchedAt ?? ""}:${doc.clean.patches}` : null;
  const blocked = !!summary?.minorHit;

  // The region list folds away while comparing side by side, to give the page its width.
  useEffect(() => setCollapsed(viewMode === "split"), [viewMode]);

  const move = useCallback(
    (d: number) => {
      if (!regions.length) return;
      const i = index < 0 ? (d > 0 ? 0 : regions.length - 1) : Math.min(regions.length - 1, Math.max(0, index + d));
      setSelected(regions[i].id);
    },
    [regions, index],
  );

  /** Deletes a region (undoable); the view stays where it is, nothing else gets selected. */
  const remove = useCallback(
    (id: string) => {
      chapter.send([{ op: "delete", id }]);
      setSelected(null);
    },
    [chapter],
  );

  const ai = useAiServices();
  /** Translates one region again: draft then polish, polish only, or Gemini from the picture (SFX). */
  const retranslate = useCallback(
    async (id: string, what: "translate" | "polish" | "look") => {
      let error: string | null = null;
      // An SFX is translated again from the picture by the draft step (Gemini or Qwen reads it).
      // Asking for it chooses the picture for this SFX (by default it is translated from its text).
      if (what === "look") {
        // The service chosen for this box stays; otherwise the settings' one is named for it.
        const r = regions.find((x) => x.id === id);
        const reader = r ? readerOf(r, ai) : null;
        if (r && reader && r.translateFrom !== reader) await chapter.send([{ op: "update", id, translateFrom: reader }]);
        error = await chapter.runStep("draft", [id]);
      }
      else {
        // Asking to translate an SFX's source chooses its text (it may have been set to the picture).
        const r = regions.find((x) => x.id === id);
        if (what === "translate" && r?.kind === "sfx" && r.translateFrom !== "text" && (r.translateFrom || r.sfxTranslator)) await chapter.send([{ op: "update", id, translateFrom: "text" }]);
        if (what === "translate" && settings.draftBackend !== "none") error = await chapter.runStep("draft", [id]);
        if (!error) error = await chapter.runStep("polish", [id]);
      }
      if (error === STOPPED) return;
      if (error) toast({ text: t(`#${numbers.get(id)} 重新翻译没有完成`, `#${numbers.get(id)}: translation failed`), detail: error, error: true });
      else toast({ text: t(`#${numbers.get(id)} 已重新翻译`, `#${numbers.get(id)} translated again`) });
    },
    [chapter, regions, ai, settings.draftBackend, toast, t, numbers],
  );

  /** Erases one region only (or puts its original back), whatever the rest of the chapter is at. */
  const erase = useCallback(
    async (id: string, how: "auto" | "nano_banana" | "restore") => {
      const error =
        how === "restore"
          ? await chapter.runJob("clean", () => post<JobStatus>("/chapters/clean/restore", { path: chapter.path, regionIds: [id] }))
          : await chapter.runJob("clean", () => post<JobStatus>("/chapters/clean/regions", { path: chapter.path, regionIds: [id], method: how }));
      if (error) toast({ text: t(`#${numbers.get(id)} 去字没有完成`, `#${numbers.get(id)}: erase failed`), detail: error, error: true });
      else toast({ text: how === "restore" ? t(`#${numbers.get(id)} 已还原为原图`, `#${numbers.get(id)} restored`) : t(`#${numbers.get(id)} 已去字`, `#${numbers.get(id)} erased`) });
    },
    [chapter, toast, t, numbers],
  );

  const run = useCallback(
    async (i: number) => {
      if (i >= steps.length) i = steps.length - 1;
      const error = await chapter.runStep(steps[i]);
      if (error === STOPPED) toast({ text: t(`已停止${stepName(steps[i], t)}，这一次的结果没有保存`, `${stepName(steps[i], t)} stopped; nothing of it was saved`) });
      else if (error) toast({ text: t(`${stepName(steps[i], t)}没有完成`, `${stepName(steps[i], t)} failed`), detail: error, error: true });
      else if (steps[i] === "export") toast({ text: t("已导出", "Exported"), detail: summary?.exportName });
    },
    [chapter, toast, t, summary],
  );

  // Keyboard: ↑↓ regions, ⌘↩ next step, ⌘Z undo, Space shows the original, 1/2/3 kind and ⏎/⌫ in review.
  useEffect(() => {
    const typing = (e: KeyboardEvent) => e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLSelectElement;
    const down = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key === "Enter") {
        e.preventDefault();
        if (!chapter.running && !blocked) run(now);
        return;
      }
      if (mod && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setFinding(true);
        return;
      }
      if (typing(e)) return;
      if (mod && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) chapter.redo();
        else chapter.undo();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        move(1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        move(-1);
      } else if (e.key === " ") {
        e.preventDefault();
        setPeek(true);
      } else if (e.key === "Escape" && tool === "brush" && strokes.length) {
        setStrokes([]);
      } else if (e.key === "Enter" && tool === "brush" && strokes.length) {
        e.preventDefault();
        applyBrush();
      } else if (e.key === "Escape") {
        setSelected(null);
        setTool("select");
      } else if (!mod && ["v", "b", "p", "h"].includes(e.key.toLowerCase())) {
        const next = ({ v: "select", b: "box", p: "brush", h: "hand" } as const)[e.key.toLowerCase() as "v" | "b" | "p" | "h"];
        setTool(next);
      } else if (tool === "brush" && (e.key === "[" || e.key === "]")) {
        setBrush((b) => ({ ...b, radius: Math.min(150, Math.max(3, Math.round(b.radius * (e.key === "]" ? 1.2 : 1 / 1.2)))) }));
      }
      else if (region && ["1", "2", "3"].includes(e.key)) chapter.send([{ op: "update", id: region.id, kind: (["bubble", "text", "sfx"] as const)[Number(e.key) - 1] }]);
      else if (reviewing && region && e.key === "Enter") {
        chapter.send([{ op: "update", id: region.id, review: "confirmed" }]);
        move(1);
      } else if (region && (e.key === "Backspace" || e.key === "Delete")) {
        e.preventDefault();
        remove(region.id);
      }
    };
    const up = (e: KeyboardEvent) => e.key === " " && setPeek(false);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", () => setPeek(false));
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [chapter, move, now, run, reviewing, region, blocked, tool, strokes, applyBrush]);

  const draw = (box: [number, number, number, number]) => {
    const id = `m${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
    chapter.send([
      {
        op: "create",
        region: { id, kind: "bubble", origin: "manual", bubbleBox: box, textBox: null, score: null, review: "confirmed" },
      },
    ]);
    setSelected(id);
    setTool("select");
  };
  const tools: [Tool, string, string, string, boolean][] = [
    ["select", "pointer", t("选择", "Select"), "V", true],
    ["box", "box", t("画框", "Draw a box"), "B", !!doc?.detection],
    ["brush", "brush", t("画笔修补", "Brush"), "P", !!doc?.detection || !!layout],
    ["hand", "hand", t("抓手（平移）", "Pan"), "H", true],
  ];

  if (!path) return null;
  const viewOptions: [ViewMode, string][] = [
    ["original", t("原图", "Original")],
    ["clean", t("去字", "Cleaned")],
    ["translated", t("译图", "Translated")],
    ["split", t("⇆ 并排对照", "⇆ Side by side")],
  ];

  return (
    <>
      <Topbar right={<span className="pill ok">{t("自动保存", "Saved automatically")}</span>}>
        <a onClick={() => go({ page: "home" })}>{t("开始", "Start")}</a>›<a onClick={() => go({ page: "library" })}>{work ? basename(work) : ""}</a>›<b>{summary?.title ?? basename(path)}</b>
      </Topbar>
      <div className="editor">
        <div className="toolbar">
          <select
            className="workflow"
            value={workflow}
            title={t("AI 辅助：识别后去字，再提取术语、初译、润色；人工翻译：只检测、审查、去字，译文由你对照原图填写", "AI-assisted, or translated by you from the original")}
            onChange={(e) => sheetWork.saveWorkflow(e.target.value as Workflow)}
          >
            <option value="ai" disabled={sheetWork.state?.sources.find((o) => o.code === sheetWork.state?.settings.sourceLanguage)?.ai === false}>
              {t("AI 辅助翻译", "AI-assisted")}
            </option>
            <option value="manual">{t("人工翻译", "Translated by hand")}</option>
          </select>
          {/* A step already done is run again only once confirmed (it replaces its results). */}
          <Stepper
            steps={steps}
            now={now}
            done={done}
            onPick={(i) => {
              if (chapter.running || blocked || !(i <= now || done[i])) return;
              if (done[i] && i !== now) setRerun(i);
              else run(i);
            }}
          />
          {chapter.running ? (
            <button
              className="btn primary danger"
              disabled={chapter.stopping}
              onClick={() => chapter.stop()}
              title={chapter.stopping ? t("做完手上这一个就停（AI 重画的框要十几秒）", "Stops after the item it is on") : t("停止后这一次的结果不会保存，章节保持原样", "Stops it; nothing of this run is saved")}
            >
              <Icon name="stop" />
              {chapter.stopping
                ? t("正在停止…", "Stopping…")
                : t(`停止${(STEPS as string[]).includes(chapter.running.step) ? stepName(chapter.running.step as Step, t) : "任务"}`, "Stop")}
            </button>
          ) : (
            <button className="btn primary" disabled={blocked || !layout} onClick={() => run(now)}>
              <Icon name={steps[now] === "export" || now >= steps.length ? "download" : steps[now] === "review" ? "check" : "play"} />
              {blocked ? t("不可翻译", "Blocked") : primaryLabel(steps[now], t)}
              <span className="kbd">{keys("⌘↩")}</span>
            </button>
          )}
          {rerun !== null && (
            <Modal
              title={t(`重新${stepName(steps[rerun], t)}？`, `Run ${stepName(steps[rerun], t)} again?`)}
              onClose={() => setRerun(null)}
              footer={
                <>
                  <button className="btn" onClick={() => setRerun(null)}>
                    {t("取消", "Cancel")}
                  </button>
                  <button
                    className="btn primary"
                    onClick={() => {
                      const i = rerun;
                      setRerun(null);
                      run(i);
                    }}
                  >
                    {t(`重新${stepName(steps[rerun], t)}`, "Run again")}
                  </button>
                </>
              }
            >
              <div>{rerunNote(steps[rerun], t)}</div>
            </Modal>
          )}
          <div className="sep" />
          <div className="seg">
            {viewOptions.map(([v, label]) => (
              <button key={v} className={v === viewMode ? "on" : ""} title={v === "clean" && !hasClean ? t("还没去字：显示的是原图", "Nothing erased yet: the original") : undefined} onClick={() => setMode(v)}>
                {label}
              </button>
            ))}
          </div>
          <span className="grow" />
          <span className="muted small nowrap">
            {t("按住", "Hold")} <span className="kbd">{t("空格", "Space")}</span> {t("看原图", "for the original")}
          </span>
          <button className="btn ghost icon" title={keys(t("撤销 ⌘Z", "Undo ⌘Z"))} disabled={!chapter.canUndo} onClick={chapter.undo}>
            <Icon name="undo" />
          </button>
          <button className="btn ghost icon" title={keys(t("重做 ⇧⌘Z", "Redo ⇧⌘Z"))} disabled={!chapter.canRedo} onClick={chapter.redo}>
            <Icon name="redo" />
          </button>
          <button className="btn" disabled={!doc?.detection} onClick={() => setFinding(true)}>
            <Icon name="search" /> {t("查找替换", "Find")}
          </button>
        </div>
        {chapter.error && (
          <div className="banner">
            <span className="grow selectable">{chapter.error}</span>
            <button className="btn small" onClick={chapter.clearError}>
              {t("知道了", "OK")}
            </button>
          </div>
        )}
        {blocked && (
          <div className="banner">
            <b>{t("这一话命中未成年人内容检查，不会进行翻译。", "This chapter failed the minors check and will not be translated.")}</b>
          </div>
        )}
        <div className="work">
          {doc?.detection ? (
            <RegionList
              regions={regions}
              numbers={numbers}
              selected={selected}
              onSelect={setSelected}
              reviewing={reviewing}
              collapsed={collapsed}
              onCollapse={setCollapsed}
              onSettleHints={(sfx) => chapter.send(regions.filter((r) => r.sfxHint).map((r) => (sfx ? { op: "update", id: r.id, kind: "sfx", sfxHint: false } : { op: "update", id: r.id, sfxHint: false })))}
            />
          ) : null}
          {layout ? (
            <Canvas
              path={path}
              layout={layout}
              regions={regions}
              revision={`${doc?.revision ?? 0}:${sheetWork.state?.settings.revision ?? 0}`}
              cleanVersion={cleanVersion}
              views={views}
              peek={peek}
              selected={selected}
              onSelect={setSelected}
              onRegionMenu={(id, x, y) => setMenu({ id, x, y })}
              liveEdit={liveEdit}
              zoom={zoom}
              onZoom={setZoom}
              showBoxes={!peek}
              numbers={numbers}
              tool={tool}
              onTypeset={(id, style) => chapter.send([Object.keys(style).length ? { op: "update", id, typeset: style } : { op: "update", id, clearTypeset: true }])}
              onBox={(id, box) => {
                const r = regions.find((x) => x.id === id);
                if (!r) return;
                chapter.send([r.kind === "bubble" && r.bubbleBox ? { op: "update", id, bubbleBox: box } : { op: "update", id, textBox: box }]);
              }}
              onTextBox={(id, box) => chapter.send([{ op: "update", id, textBox: box }])}
              onShape={(id, quad, box) => {
                const r = regions.find((x) => x.id === id);
                if (!r) return;
                if (quad) chapter.send([{ op: "update", id, quad }]);
                else chapter.send([{ op: "update", id, clearQuad: true, ...(r.kind === "bubble" && r.bubbleBox ? { bubbleBox: box } : { textBox: box }) }]);
              }}
              onDraw={draw}
              brush={(scale, stripEl) => (
                <BrushLayer scale={scale} stripEl={stripEl} settings={brush} pending={strokes} onStroke={(points) => setStrokes((s) => [...s, { points, radius: brush.radius }])} />
              )}
              tools={
                !doc?.detection && !chapter.running ? (
                  <div className="canvas-empty">
                    <h2>{t("先检测这一话的文字", "First, find the text in this chapter")}</h2>
                    <p className="muted">{t("自动找出气泡、旁白和拟声词，之后由你审查。", "Bubbles, captions and SFX are found for you to review.")}</p>
                    <button className="btn primary" disabled={sheetWork.state?.saved === false} onClick={() => run(0)}>
                      <Icon name="play" /> {t("检测", "Detect")}
                    </button>
                  </div>
                ) : (
                  <>
                    <div className="canvas-tools">
                      {tools.map(([k, icon, label, key, enabled]) => (
                        <button key={k} className={tool === k ? "on" : ""} disabled={!enabled} onClick={() => setTool(k)} aria-label={`${label} ${key}`}>
                          <Icon name={icon} />
                          <span className="tool-key">{key}</span>
                          <span className="tool-tip">
                            {label} <span className="kbd">{key}</span>
                          </span>
                        </button>
                      ))}
                    </div>
                    {tool === "brush" && (
                      <BrushBar settings={brush} onChange={setBrush} chapter={chapter} busy={!!chapter.running} pending={strokes.length} onApply={applyBrush} onClear={() => setStrokes([])} />
                    )}
                    {tool === "box" && <div className="tool-hint">{t("在图上拖出一个框；Esc 退出", "Drag on the page to draw a box; Esc to stop")}</div>}
                  </>
                )
              }
            />
          ) : (
            <div className="canvas">{!chapter.error && <div className="canvas-empty muted">{t("读取中…", "Loading…")}</div>}</div>
          )}
          {doc?.detection &&
            (reviewing ? (
              <ReviewInspector r={region} number={region ? numbers.get(region.id) : undefined} chapter={chapter} />
            ) : (
              <Inspector workflow={workflow} r={region} number={region ? numbers.get(region.id) : undefined} chapter={chapter} onNext={() => move(1)} onPrev={() => move(-1)} onDelete={remove} work={sheetWork} onLive={setLiveEdit} />
            ))}
        </div>
        <StatusBar chapter={chapter} />
        {sheetWork.state && !sheetWork.state.saved && <WorkSetup work={sheetWork} title={work ? basename(work) : ""} />}
        {menu && (
          <RegionMenu
            {...menu}
            region={regions.find((r) => r.id === menu.id) ?? null}
            onKind={(kind) => chapter.send([{ op: "update", id: menu.id, kind }])}
            onDelete={() => remove(menu.id)}
            onRedo={(what) => retranslate(menu.id, what)}
            onSpread={() =>
              chapter
                .runJob("draft", () => post<JobStatus>("/chapters/sfx/spots", { path: chapter.path, regionIds: [menu.id] }))
                .then((e) =>
                  e === STOPPED
                    ? undefined
                    : e
                      ? toast({ text: t("没有拆分", "Not split"), detail: e, error: true })
                      : toast({ text: t("已按原图位置拆成多个框", "Split into one box per place") }),
                )
            }
            canTranslate={!blocked && !!doc?.ocr && !!summary?.glossary}
            translateNote={
              blocked
                ? t("内容检查未通过：这一话不能翻译", "Content check failed: this chapter is not translated")
                : !doc?.ocr
                  ? t("先识别文字，才能翻译", "Read the text first")
                  : !summary?.glossary
                    ? t("先提取术语（含内容检查），才能翻译", "Extract the terms (content check) first")
                    : null
            }
            manual={workflow === "manual"}
            onErase={(how) => erase(menu.id, how)}
            styles={sheetWork.sheet}
            currentStyle={(() => {
              const r = regions.find((x) => x.id === menu.id);
              return r ? styleIdOf(sheetWork.defaults, r) : "";
            })()}
            onStyle={(id) => {
              const r = regions.find((x) => x.id === menu.id);
              if (!r) return;
              const kindDefault = styleIdOf(sheetWork.defaults, { ...r, style: null });
              chapter.send([id === kindDefault ? { op: "update", id: menu.id, clearStyle: true } : { op: "update", id: menu.id, style: id }]);
            }}
            onUpright={() => chapter.send([{ op: "update", id: menu.id, clearQuad: true }])}
            canErase={!!doc?.reviewedAt}
            eraseNote={!doc?.reviewedAt ? t("先完成审查，才能去字", "Finish the review first") : null}
            busy={
              chapter.running
                ? t(
                    `${(STEPS as string[]).includes(chapter.running.step) ? stepName(chapter.running.step as Step, t) : "任务"}进行中：现在点的操作会排队，完成后自动执行`,
                    "A job is running on this chapter: what you pick now runs after it",
                  )
                : null
            }
            erased={hasClean}
            onClose={() => setMenu(null)}
          />
        )}
        {finding && <FindReplace chapter={chapter} work={work} title={summary?.title ?? basename(path)} onClose={() => setFinding(false)} onSelect={setSelected} />}
      </div>
    </>
  );
}
