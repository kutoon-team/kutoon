// One chapter in the editor: its layout and regions, edits (with conflict reload and undo), and the
// pipeline steps run as engine jobs.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, EngineError, follow, post } from "../api";
import type { ChapterRegions, ChapterState, ReviewRegion, StripLayout, TypesetStyle } from "../contract/chapter_state";
import type { JobStatus } from "../contract/job_status";
import type { ChapterSummary } from "../contract/series_state";

export type Region = ReviewRegion;
export type Layout = StripLayout;
/** Manual lettering as the editor handles it: only the fields set by hand. */
export type Style = Partial<TypesetStyle>;
/** A region the editor creates (the engine fills in the rest). */
export type NewRegion = Pick<Region, "id" | "kind" | "origin" | "bubbleBox" | "textBox" | "score"> & Partial<Region>;
export type Box = [number, number, number, number];

export type Op =
  | { op: "create"; region: Region | NewRegion }
  | { op: "delete"; id: string }
  | ({ op: "update"; id: string } & Partial<{
      kind: Region["kind"];
      bubbleBox: Box;
      textBox: Box;
      clearBubbleBox: boolean;
      clearTextBox: boolean;
      review: "pending" | "confirmed";
      sourceText: string;
      sfxHint: boolean;
      draftText: string;
      translation: string;
      sfxReading: string;
      /** An SFX's guessed translation checked and kept. */
      sfxConfirmed: boolean;
      /** Print or drawn: how the text is read (apart from the kind, which gives the style). */
      glyphs: "print" | "drawn";
      /** A drawn SFX: translated from the picture or from its source text. */
      translateFrom: "text" | "picture" | "gemini" | "qwen";
      typeset: Style;
      clearTypeset: boolean;
      style: string;
      clearStyle: boolean;
      quad: [number, number][];
      clearQuad: boolean;
    }>);

export type Step = "detect" | "review" | "ocr" | "clean" | "glossary" | "draft" | "polish" | "export";
/** 去字 right after 识别 (user's order, 2026-12-23): the pages are cleaned while translating. */
export const STEPS: Step[] = ["detect", "review", "ocr", "clean", "glossary", "draft", "polish", "export"];

/** The box a region is drawn and selected by: the bubble's outline, else its text. */
export function boxOf(r: Region): Box {
  return ((r.kind === "bubble" && r.bubbleBox) || r.textBox || r.bubbleBox || [0, 0, 0, 0]) as Box;
}

/** Which slice a strip row is on. */
export function sliceAt(layout: Layout, y: number): number {
  const i = layout.slices.findIndex((s) => y < s.offsetY + s.stripHeight);
  return i < 0 ? layout.slices.length - 1 : i;
}

/** An update op putting back what `op` changes on `before` (for undo). */
function inverse(before: Region | undefined, op: Op): Op | null {
  if (op.op === "create") return { op: "delete", id: op.region.id };
  if (!before) return null;
  if (op.op === "delete") return { op: "create", region: before };
  const back: Op = { op: "update", id: op.id };
  if (op.kind) back.kind = before.kind;
  if (op.bubbleBox || op.clearBubbleBox) before.bubbleBox ? (back.bubbleBox = before.bubbleBox as Box) : (back.clearBubbleBox = true);
  if (op.textBox || op.clearTextBox) before.textBox ? (back.textBox = before.textBox as Box) : (back.clearTextBox = true);
  if (op.review) back.review = before.review ?? "pending";
  if (op.sourceText !== undefined) back.sourceText = before.sourceText ?? "";
  if (op.draftText !== undefined) back.draftText = before.draftText ?? "";
  if (op.translation !== undefined) back.translation = before.translation ?? "";
  if (op.sfxReading !== undefined) back.sfxReading = before.sfxReading ?? "";
  if (op.glyphs) back.glyphs = (before.glyphs ?? (before.kind === "sfx" ? "drawn" : "print")) as "print" | "drawn";
  if (op.translateFrom) back.translateFrom = before.translateFrom ?? (before.sfxTranslator ? "picture" : "text");
  if (op.sfxHint !== undefined) back.sfxHint = before.sfxHint ?? false;
  if (op.typeset !== undefined || op.clearTypeset) before.typeset ? (back.typeset = before.typeset) : (back.clearTypeset = true);
  if (op.style !== undefined || op.clearStyle) before.style ? (back.style = before.style) : (back.clearStyle = true);
  if (op.quad || op.clearQuad) {
    // The box goes back too (a quad sets it to its bounds).
    if (before.kind === "bubble" && before.bubbleBox) back.bubbleBox = before.bubbleBox as Box;
    else if (before.textBox) back.textBox = before.textBox as Box;
    before.quad ? (back.quad = before.quad as [number, number][]) : (back.clearQuad = true);
  }
  return back;
}

/** The edit applied locally, so the screen answers at once (the engine's answer replaces it). */
function applyLocally(regions: Region[], ops: Op[]): Region[] {
  let out = regions;
  for (const op of ops) {
    if (op.op === "create") out = [...out, op.region as Region];
    else if (op.op === "delete") out = out.filter((r) => r.id !== op.id);
    else
      out = out.map((r) => {
        if (r.id !== op.id) return r;
        const { op: _o, id: _i, clearBubbleBox, clearTextBox, clearTypeset, clearStyle, clearQuad, sfxConfirmed, ...fields } = op;
        const next: Region = { ...r, ...fields } as Region;
        if (sfxConfirmed || fields.translation !== undefined || fields.sfxReading !== undefined) next.sfxGuessed = false;
        if (fields.glyphs) next.glyphsEdited = true;
        if (clearQuad) next.quad = null;
        if (fields.quad) {
          // As the engine: the region's box becomes the quad's bounds.
          const xs = fields.quad.map((p) => p[0]);
          const ys = fields.quad.map((p) => p[1]);
          const b: Box = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
          if (next.kind === "bubble" && next.bubbleBox) next.bubbleBox = b;
          else next.textBox = b;
        } else if (r.quad && !clearQuad && (fields.textBox || fields.bubbleBox)) {
          next.quad = null; // the engine's answer carries the quad along; until then, the plain box
        }
        if (clearBubbleBox) next.bubbleBox = null;
        if (clearTextBox) next.textBox = null;
        if (clearTypeset) next.typeset = null;
        if (clearStyle) next.style = null;
        return next;
      });
  }
  return out;
}

export interface Running {
  step: Step | "attach" | "other";
  job: JobStatus | null;
}

export function useChapter(path: string) {
  const [state, setState] = useState<ChapterState | null>(null);
  const [summary, setSummary] = useState<ChapterSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState<Running | null>(null);
  const doc = useRef<ChapterRegions | null>(null);
  const undoStack = useRef<Op[][]>([]);
  const redoStack = useRef<Op[][]>([]);
  const [, bump] = useState(0);
  const queue = useRef<Promise<unknown>>(Promise.resolve());

  const loadSummary = useCallback(async () => {
    const series = await api.series(path);
    setSummary(series.chapters.find((c) => c.path === path) ?? null);
  }, [path]);

  const load = useCallback(async () => {
    try {
      const s = await post<ChapterState>("/chapters/state", { path });
      doc.current = s.regions;
      setState(s);
      setError(null);
      loadSummary().catch(() => undefined);
    } catch (e) {
      setError((e as EngineError).message);
    }
  }, [path, loadSummary]);

  useEffect(() => {
    setState(null);
    undoStack.current = [];
    redoStack.current = [];
    load();
  }, [load]);

  const setRegions = (regions: ChapterRegions) => {
    doc.current = regions;
    setState((s) => (s ? { ...s, regions } : s));
  };

  /** Applies edits (queued, so a fast typist never sends a stale revision). */
  const send = useCallback(
    (ops: Op[], record: "undo" | "redo" | "none" = "undo") => {
      if (!ops.length || !doc.current) return Promise.resolve();
      const before = doc.current.regions;
      const inverses = ops
        .map((op) => inverse(before.find((r) => r.id === (op.op === "create" ? op.region.id : op.id)), op))
        .filter((x): x is Op => x !== null)
        .reverse();
      if (record === "undo") {
        undoStack.current.push(inverses);
        redoStack.current = [];
      } else if (record === "redo") undoStack.current.push(inverses);
      setRegions({ ...doc.current, regions: applyLocally(before, ops) });
      const run = async () => {
        const base = doc.current!;
        try {
          setRegions(await post<ChapterRegions>("/chapters/regions/edit", { path, baseRevision: base.revision, ops }));
        } catch (e) {
          setError((e as EngineError).message);
          await load(); // conflict or refusal: show what is saved
        }
        bump((n) => n + 1);
      };
      const next = queue.current.then(run, run);
      queue.current = next;
      return next;
    },
    [path, load],
  );

  const undo = useCallback(() => {
    const ops = undoStack.current.pop();
    if (!ops || !doc.current) return;
    const before = doc.current.regions;
    redoStack.current.push(
      ops
        .map((op) => inverse(before.find((r) => r.id === (op.op === "create" ? op.region.id : op.id)), op))
        .filter((x): x is Op => x !== null)
        .reverse(),
    );
    send(ops, "none");
  }, [send]);

  const redo = useCallback(() => {
    const ops = redoStack.current.pop();
    if (ops) send(ops, "redo");
  }, [send]);

  // One job per chapter at a time (the engine refuses a second): a job asked for while another
  // runs (one region erased during the whole chapter's 去字) waits its turn instead.
  const tail = useRef<Promise<void>>(Promise.resolve());
  const [queued, setQueued] = useState(0);
  // Bumped by stop(): jobs queued before it are dropped.
  const generation = useRef(0);
  const current = useRef<string | null>(null);
  // Stop asked, the job not ended yet (it stops after the region or item it is on).
  const [stopping, setStopping] = useState(false);

  /** Runs an engine job for this chapter and reloads when it ends; resolves to the error, if any. */
  const runJob = useCallback(
    async (step: Running["step"], start: () => Promise<JobStatus>): Promise<string | null> => {
      const before = tail.current;
      let release = () => {};
      tail.current = new Promise<void>((r) => (release = r));
      const mine = generation.current;
      setQueued((n) => n + 1);
      await before;
      setQueued((n) => n - 1);
      if (generation.current !== mine) {
        release();
        return STOPPED;
      }
      setRunning({ step, job: null });
      try {
        const started = await start();
        current.current = started.id;
        if (generation.current !== mine) await post(`/jobs/${started.id}/cancel`, {}).catch(() => undefined);
        const done = await follow(started, (job) => setRunning({ step, job }));
        await load();
        if (done.state === "failed" && done.error?.code === "cancelled") return STOPPED;
        return done.state === "failed" ? (done.error?.message ?? "failed") : null;
      } catch (e) {
        await load();
        return (e as EngineError).message;
      } finally {
        current.current = null;
        setStopping(false);
        setRunning(null);
        release();
      }
    },
    [load],
  );

  const runStep = useCallback(
    async (step: Step, regionIds?: string[]): Promise<string | null> => {
      const body = { path, ...(regionIds ? { regionIds } : {}) };
      switch (step) {
        case "review":
          try {
            setRegions(await post<ChapterRegions>("/chapters/review", { path, baseRevision: doc.current?.revision ?? 0, complete: true }));
            await loadSummary();
            return null;
          } catch (e) {
            return (e as EngineError).message;
          }
        case "export":
          return runJob(step, async () => (await api.exportChapter(path)).job);
        default:
          return runJob(step, () => post<JobStatus>(`/chapters/${step}`, step === "detect" ? { path } : body));
      }
    },
    [path, runJob, loadSummary],
  );

  // A job started before this chapter was (re)opened (left the editor, or the page reloaded): show
  // it running again, and reload when it ends, instead of offering to start it a second time.
  useEffect(() => {
    let alive = true;
    post<JobStatus | null>("/chapters/job", { path })
      .then((job) => {
        if (!alive || !job) return;
        const step = (STEPS as string[]).includes(job.kind) ? (job.kind as Step) : "other";
        runJob(step, async () => job);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [path]); // eslint-disable-line react-hooks/exhaustive-deps

  return {
    path,
    state,
    layout: state?.layout ?? null,
    regions: state?.regions.regions ?? [],
    doc: state?.regions ?? null,
    summary,
    error,
    clearError: () => setError(null),
    running,
    /** Jobs waiting for the running one. */
    queued,
    load,
    send,
    undo,
    redo,
    canUndo: undoStack.current.length > 0,
    canRedo: redoStack.current.length > 0,
    runStep,
    runJob,
    /** Stops the running job (its results are not saved) and drops what waits behind it. */
    stopping,
    stop: async () => {
      generation.current += 1;
      if (current.current) setStopping(true);
      if (current.current) await post(`/jobs/${current.current}/cancel`, {}).catch(() => undefined);
    },
  };
}

export type ChapterApi = ReturnType<typeof useChapter>;

/** What a stopped (or dropped) job resolves to: not an error to show. */
export const STOPPED = "stopped";

export type Workflow = "ai" | "manual";

/** The steps of a workflow: a person translating from the original needs no OCR, terms or drafts. */
export function stepsOf(workflow: Workflow): Step[] {
  return workflow === "manual" ? ["detect", "review", "clean", "export"] : STEPS;
}

/** Which steps a workflow has done: the index (into `stepsOf`) of the first one not done. */
export function currentStepOf(workflow: Workflow, s: ChapterSummary | null, doc: ChapterRegions | null, skipDraft = false): number {
  if (workflow === "ai") return currentStep(s, doc, skipDraft);
  if (!doc?.detection) return 0;
  if (!doc.reviewedAt) return 1;
  if (!doc.clean) return 2;
  if (s && !s.exportedAt) return 3;
  return 4;
}

/** Whether one step has run on this chapter. */
export function stepDone(step: Step, s: ChapterSummary | null, doc: ChapterRegions | null, skipDraft = false): boolean {
  switch (step) {
    case "detect":
      return !!doc?.detection;
    case "review":
      return !!doc?.reviewedAt;
    case "ocr":
      return !!doc?.ocr;
    case "clean":
      return !!doc?.clean;
    case "glossary":
      return !!s?.glossary;
    case "draft":
      return !!doc?.draft || skipDraft;
    case "polish":
      return !!doc?.polish;
    case "export":
      return !!s?.exportedAt;
  }
}

/** The first step not done yet (8: everything is). */
export function currentStep(s: ChapterSummary | null, doc: ChapterRegions | null, skipDraft = false): number {
  if (!doc?.detection) return 0;
  if (!doc.reviewedAt) return 1;
  if (!doc.ocr) return 2;
  if (!doc.clean) return 3;
  if (s && !s.glossary) return 4;
  if (!doc.draft && !skipDraft) return 5;
  if (!doc.polish) return 6;
  if (s && !s.exportedAt) return 7;
  return 8;
}
