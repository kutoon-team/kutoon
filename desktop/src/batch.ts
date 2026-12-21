// Batch processing of a work's chapters, in two passes like the Mac app: first detection (then a
// person reviews the boxes), then everything after the review up to the export. The queue lives
// outside the pages, so it keeps going while the user edits another chapter.
import { useSyncExternalStore } from "react";
import { api, follow, post, type EngineError } from "./api";
import type { JobStatus } from "./contract/job_status";
import type { ChapterSummary } from "./contract/series_state";

export type BatchStep = "detect" | "ocr" | "glossary" | "draft" | "polish" | "clean" | "export";

export interface BatchItem {
  path: string;
  title: string;
  steps: BatchStep[];
  state: "queued" | "running" | "done" | "failed" | "skipped";
  step?: BatchStep;
  job?: JobStatus | null;
  error?: string;
}

interface Batch {
  items: BatchItem[];
  running: boolean;
  cancelled: boolean;
}

let batch: Batch = { items: [], running: false, cancelled: false };
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());
const set = (change: Partial<Batch>) => {
  batch = { ...batch, ...change };
  emit();
};
const setItem = (i: number, change: Partial<BatchItem>) => set({ items: batch.items.map((x, j) => (j === i ? { ...x, ...change } : x)) });

export function useBatch(): Batch {
  return useSyncExternalStore(
    (l) => (listeners.add(l), () => listeners.delete(l)),
    () => batch,
  );
}

/** What is left to do for a chapter in a pass ("detect": pass ①; "translate": pass ②). */
export function stepsFor(c: ChapterSummary, pass: "detect" | "translate", skipDraft: boolean, exportToo: boolean, manual = false): BatchStep[] {
  if (c.minorHit) return [];
  if (pass === "detect") return c.detected ? [] : ["detect"];
  if (!c.reviewed) return [];
  const steps: BatchStep[] = [];
  if (manual) {
    // A person translates: the pages are erased for them, and exported once lettered.
    if (!c.clean) steps.push("clean");
    if (exportToo && c.clean && !c.exportedAt) steps.push("export");
    return steps;
  }
  if (!c.ocr) steps.push("ocr");
  if (!c.glossary) steps.push("glossary");
  if (!c.draft && !skipDraft) steps.push("draft");
  if (!c.polish) steps.push("polish");
  if (!c.clean) steps.push("clean");
  if (exportToo && !c.exportedAt) steps.push("export");
  return steps;
}

export async function startBatch(items: { path: string; title: string; steps: BatchStep[] }[], onChapterDone?: () => void, format = "jpg", quality = 92) {
  if (batch.running) return;
  set({ items: items.map((x) => ({ ...x, state: "queued" })), running: true, cancelled: false });
  for (let i = 0; i < batch.items.length; i++) {
    if (batch.cancelled) break;
    const item = batch.items[i];
    setItem(i, { state: "running" });
    let failed: string | null = null;
    for (const step of item.steps) {
      if (batch.cancelled) break;
      setItem(i, { step, job: null });
      try {
        const job = step === "export" ? (await api.exportChapter(item.path, format, quality)).job : await post<JobStatus>(`/chapters/${step}`, { path: item.path });
        const done = await follow(job, (j) => setItem(i, { job: j }));
        if (done.state === "failed") failed = done.error?.message ?? "failed";
      } catch (e) {
        failed = (e as EngineError).message;
      }
      if (failed) break;
      if (step === "glossary") {
        // The content check runs with the extraction: a flagged chapter is not translated.
        const series = await api.series(item.path).catch(() => null);
        if (series?.chapters.find((c) => c.path === item.path)?.minorHit) {
          setItem(i, { state: "skipped", error: "minor", step: undefined, job: undefined });
          break;
        }
      }
    }
    if (batch.items[i].state === "running") setItem(i, failed ? { state: "failed", error: failed, job: undefined } : { state: "done", step: undefined, job: undefined });
    onChapterDone?.();
  }
  set({ running: false });
}

export function cancelBatch() {
  set({ cancelled: true });
}

export function clearBatch() {
  if (!batch.running) set({ items: [] });
}
