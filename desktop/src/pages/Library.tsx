import { useCallback, useEffect, useState } from "react";
import { api, follow, type EngineError } from "../api";
import type { ChapterSummary, SeriesState } from "../contract/series_state";
import { useT, type T } from "../i18n";
import { useApp } from "../state";
import { cancelBatch, clearBatch, startBatch, stepsFor, useBatch, type BatchStep } from "../batch";
import { Bar, basename, Modal, percent, Topbar, useToast } from "../ui";
import { revealItemInDir } from "@tauri-apps/plugin-opener";
import { useWorkSettings } from "../styles/sheet";
import { WorkSetup } from "./WorkSetup";

export const STEP_KEYS = ["detected", "reviewed", "ocr", "clean", "glossary", "draft", "polish", "exportedAt"] as const;
/** A person translating needs only these (no OCR, terms or drafts). */
export const MANUAL_KEYS = ["detected", "reviewed", "clean", "exportedAt"] as const;
type Key = (typeof STEP_KEYS)[number];
const keysOf = (manual: boolean): readonly Key[] => (manual ? MANUAL_KEYS : STEP_KEYS);
const keyName = (k: Key, t: T) =>
  ({ detected: t("检测", "Detect"), reviewed: t("审查", "Review"), ocr: t("识别", "OCR"), glossary: t("术语", "Glossary"), draft: t("初译", "Draft"), polish: t("润色", "Polish"), clean: t("去字", "Clean"), exportedAt: t("导出", "Export") })[k];

export function stepNames(t: T): string[] {
  return [t("检测", "Detect"), t("审查", "Review"), t("识别", "OCR"), t("术语", "Glossary"), t("初译", "Draft"), t("润色", "Polish"), t("去字", "Clean"), t("导出", "Export")];
}

/** How far a chapter is: the index of its first step not done (8 = all done). */
export function progressOf(c: ChapterSummary, manual = false): number {
  const keys = keysOf(manual);
  const i = keys.findIndex((k) => !c[k]);
  return i < 0 ? keys.length : i;
}

function status(c: ChapterSummary, t: T, manual = false): [string, string] {
  if (c.minorHit) return ["warn", t("内容检查未通过", "Content check failed")];
  if (!c.detected) return ["", t(`未开始 · ${c.images} 张`, `Not started · ${c.images} pages`)];
  if (!c.reviewed) return ["amber", t("待审查 · 需要你", "Needs your review")];
  if (c.pendingSfx > 0) return ["amber", t(`${c.pendingSfx} 个拟声词待确认`, `${c.pendingSfx} SFX to confirm`)];
  if (c.exportedAt) {
    const d = new Date(c.exportedAt);
    return ["ok", t(`已导出 · ${d.getMonth() + 1}-${d.getDate()}`, `Exported · ${d.toLocaleDateString()}`)];
  }
  const next = keyName(keysOf(manual)[progressOf(c, manual)] ?? "exportedAt", t);
  return ["info", t(`下一步：${next}`, `Next: ${next}`)];
}

function batchStepName(step: BatchStep, t: T): string {
  return { detect: t("检测", "Detect"), ocr: t("识别", "OCR"), glossary: t("术语", "Glossary"), draft: t("初译", "Draft"), polish: t("润色", "Polish"), clean: t("去字", "Clean"), export: t("导出", "Export") }[step];
}

function BatchDialog({ chapters, onClose, onChanged, manual }: { chapters: ChapterSummary[]; onClose: () => void; onChanged: () => void; manual: boolean }) {
  const t = useT();
  const { settings } = useApp();
  const batch = useBatch();
  const [pass, setPass] = useState<"detect" | "translate">(chapters.some((c) => !c.detected) ? "detect" : "translate");
  const [exportToo, setExportToo] = useState(true);
  const skipDraft = settings.draftBackend === "none";
  const plan = chapters.map((c) => ({ c, steps: stepsFor(c, pass, skipDraft, exportToo, manual) }));
  const [off, setOff] = useState<Set<string>>(new Set());
  const todo = plan.filter((p) => p.steps.length && !off.has(p.c.path));
  const count = (k: "detect" | "translate") => chapters.filter((c) => stepsFor(c, k, skipDraft, true, manual).length).length;
  const running = batch.running || batch.items.length > 0;

  return (
    <Modal
      title={t("批量处理", "Batch processing")}
      subtitle={t("分两段：先批量检测，你审查框；再把审查过的话一路做到导出。", "Two passes: detect, you review the boxes, then everything up to the export.")}
      onClose={onClose}
      wide
      footer={
        running ? (
          <>
            <span className="muted small grow">{batch.running ? t("关掉这个窗口也会继续；进度也显示在作品库里。", "It keeps going if you close this.") : t("已结束", "Finished")}</span>
            {batch.running ? (
              <button className="btn" disabled={batch.cancelled} onClick={cancelBatch}>
                {batch.cancelled ? t("做完当前一步后停止…", "Stopping after this step…") : t("停止", "Stop")}
              </button>
            ) : (
              <button className="btn" onClick={clearBatch}>
                {t("清空列表", "Clear")}
              </button>
            )}
          </>
        ) : (
          <>
            <span className="muted small grow">{t(`${todo.length} 话`, `${todo.length} chapters`)}</span>
            <button className="btn" onClick={onClose}>
              {t("取消", "Cancel")}
            </button>
            <button
              className="btn primary"
              disabled={!todo.length}
              onClick={() => startBatch(todo.map((p) => ({ path: p.c.path, title: p.c.title, steps: p.steps })), onChanged)}
            >
              {pass === "detect" ? t("开始检测", "Start detecting") : t("开始翻译", "Start translating")}
            </button>
          </>
        )
      }
    >
      {running ? (
        <table className="tbl">
          <thead>
            <tr>
              <th>{t("章节", "Chapter")}</th>
              <th>{t("步骤", "Steps")}</th>
              <th style={{ width: 220 }}>{t("状态", "Status")}</th>
            </tr>
          </thead>
          <tbody>
            {batch.items.map((x) => (
              <tr key={x.path}>
                <td>{x.title}</td>
                <td className="muted small">{x.steps.map((s) => batchStepName(s, t)).join(" → ")}</td>
                <td>
                  {x.state === "running" ? (
                    <div className="row">
                      <span className="small nowrap">{x.step && batchStepName(x.step, t)}</span>
                      <Bar value={percent(x.job)} />
                    </div>
                  ) : x.state === "done" ? (
                    <span className="pill ok">{t("完成", "Done")}</span>
                  ) : x.state === "failed" ? (
                    <span className="pill warn" title={x.error}>
                      {t("出错：", "Failed: ")}
                      {x.error?.slice(0, 40)}
                    </span>
                  ) : x.state === "skipped" ? (
                    <span className="pill warn">{t("内容检查未通过，已跳过", "Content check: skipped")}</span>
                  ) : (
                    <span className="muted">{t("排队", "Queued")}</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <>
          <div className="seg">
            <button className={pass === "detect" ? "on" : ""} onClick={() => setPass("detect")}>
              {t(`① 批量检测（${count("detect")} 话）`, `① Detect (${count("detect")})`)}
            </button>
            <button className={pass === "translate" ? "on" : ""} onClick={() => setPass("translate")}>
              {manual ? t(`② 批量去字（${count("translate")} 话）`, `② Erase (${count("translate")})`) : t(`② 批量翻译（${count("translate")} 话）`, `② Translate (${count("translate")})`)}
            </button>
          </div>
          {pass === "translate" && manual && (
            <div className="note">{t("人工翻译：只处理已审查的话，把所有框里的原文擦掉；译文由你对照原图填写，填好后再导出。", "Translated by hand: reviewed chapters are erased (every box); you type the translations, then export.")}</div>
          )}
          {pass === "translate" && !manual && (
            <div className="note">
              {t("只处理已审查的话：识别 → 去字 → 术语（含内容检查）→ 初译 → 润色 → 导出。命中内容检查的话自动跳过。", "Only reviewed chapters: OCR → clean → terms (content check) → draft → polish → export. Flagged chapters are skipped.")}
            </div>
          )}
          <table className="tbl">
            <thead>
              <tr>
                <th style={{ width: 36 }} />
                <th>{t("章节", "Chapter")}</th>
                <th>{t("要做的", "To do")}</th>
              </tr>
            </thead>
            <tbody>
              {plan.map(({ c, steps }) => (
                <tr key={c.path} className={steps.length ? "" : "muted"}>
                  <td>
                    <input
                      type="checkbox"
                      disabled={!steps.length}
                      checked={!!steps.length && !off.has(c.path)}
                      onChange={(e) =>
                        setOff((s) => {
                          const n = new Set(s);
                          if (e.target.checked) n.delete(c.path);
                          else n.add(c.path);
                          return n;
                        })
                      }
                    />
                  </td>
                  <td>{c.title}</td>
                  <td className="small">
                    {steps.length
                      ? steps.map((s) => batchStepName(s, t)).join(" → ")
                      : c.minorHit
                        ? t("内容检查未通过", "Content check failed")
                        : pass === "translate" && !c.reviewed
                          ? t("还没审查（先在编辑器里审查框）", "Not reviewed yet")
                          : t("不需要", "Nothing to do")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {pass === "translate" && (
            <label className="check">
              <input type="checkbox" checked={exportToo} onChange={(e) => setExportToo(e.target.checked)} /> {t("完成后导出到「译图」文件夹", "Export to 译图 when done")}
            </label>
          )}
        </>
      )}
    </Modal>
  );
}

function Row({ index, chapter, onChanged, manual }: { index: number; chapter: ChapterSummary; onChanged: () => void; manual: boolean }) {
  const t = useT();
  const toast = useToast();
  const { openChapter, work } = useApp();
  const [exporting, setExporting] = useState<number | null | undefined>(undefined);
  const queued = useBatch().items.find((x) => x.path === chapter.path && (x.state === "running" || x.state === "queued"));
  const at = progressOf(chapter, manual);
  const [tone, label] = status(chapter, t, manual);
  const exportIt = async () => {
    setExporting(null);
    try {
      const started = await api.exportChapter(chapter.path);
      const done = await follow(started.job, (j) => setExporting(percent(j)));
      if (done.state === "failed") toast({ text: t(`${chapter.title} 导出失败`, `${chapter.title}: export failed`), detail: done.error?.message, error: true });
      else
        toast({
          text: t(`${chapter.title} 已导出 ${chapter.images} 张`, `${chapter.title}: ${chapter.images} pages exported`),
          detail: started.output,
          action: { label: t("显示文件夹", "Show folder"), run: () => revealItemInDir(started.output) },
        });
      onChanged();
    } catch (e) {
      toast({ text: t("导出失败", "Export failed"), detail: (e as EngineError).message, error: true });
    } finally {
      setExporting(undefined);
    }
  };
  return (
    <div className="trow clickable" onDoubleClick={() => openChapter(chapter.path, work ?? undefined)}>
      <span className="muted">{index + 1}</span>
      <b className="ellipsis" title={chapter.path}>
        {chapter.title}
      </b>
      <div className="pipe" title={keysOf(manual).map((k) => keyName(k, t)).join(" · ")}>
        {keysOf(manual).map((k, i) => (
          <i key={k} className={chapter[k] ? "d" : k === "glossary" && chapter.minorHit ? "x" : i === at && chapter.detected ? "r" : ""} />
        ))}
      </div>
      {exporting !== undefined ? (
        <Bar value={exporting} />
      ) : queued ? (
        queued.state === "running" ? (
          <div className="row">
            <span className="small nowrap">{queued.step && batchStepName(queued.step, t)}</span>
            <Bar value={percent(queued.job)} />
          </div>
        ) : (
          <span className="pill">{t("批量排队中", "Queued")}</span>
        )
      ) : (
        <span className={`pill ${tone}`}>{label}</span>
      )}
      <div className="tact">
        <button className="btn small primary" onClick={() => openChapter(chapter.path, work ?? undefined)}>
          {t("打开", "Open")}
        </button>
        <button className="btn small" disabled={!chapter.clean || exporting !== undefined || chapter.minorHit} onClick={exportIt}>
          {t("导出", "Export")}
        </button>
      </div>
    </div>
  );
}

export function Library() {
  const t = useT();
  const { work, ready, go } = useApp();
  const [series, setSeries] = useState<SeriesState | null>(null);
  const workSettings = useWorkSettings(series?.chapters[0]?.path ?? null);
  const manual = workSettings.state?.settings.workflow === "manual";
  const [error, setError] = useState<string | null>(null);
  const [batching, setBatching] = useState(false);
  const batch = useBatch();
  const load = useCallback(() => {
    if (!work || !ready) return;
    api.series(work).then(
      (s) => {
        setSeries(s);
        setError(null);
      },
      (e: EngineError) => setError(e.message),
    );
  }, [work, ready]);
  useEffect(load, [load]);

  if (!work) return null;
  const chapters = series?.chapters ?? [];
  const exported = chapters.filter((c) => c.exportedAt).length;
  const pendingSfx = chapters.reduce((n, c) => n + c.pendingSfx, 0);
  const started = chapters.filter((c) => c.detected && !c.exportedAt).length;
  return (
    <>
      <Topbar right={<button className="btn small ghost" onClick={load}>{t("刷新", "Refresh")}</button>}>
        <a onClick={() => go({ page: "home" })}>{t("开始", "Start")}</a>›<b>{series?.title ?? basename(work)}</b>
      </Topbar>
      <div className="page">
        <div className="lib-head">
          <div className="cover" style={chapters[0] ? { backgroundImage: `url("${api.imageUrl(chapters[0].path, 0)}")` } : undefined} />
          <div className="grow">
            <div className="muted small selectable">{work}</div>
            <h1>{series?.title ?? basename(work)}</h1>
            <div className="stats">
              <div>
                <b>{chapters.length}</b>
                <span>{t("话", "chapters")}</span>
              </div>
              <div>
                <b>{exported}</b>
                <span>{t("已导出", "exported")}</span>
              </div>
              <div>
                <b>{started}</b>
                <span>{t("进行中", "in progress")}</span>
              </div>
              <div>
                <b>{pendingSfx}</b>
                <span>{t("待确认拟声词", "SFX to confirm")}</span>
              </div>
            </div>
          </div>
          <div className="row">
            <button className="btn" onClick={() => go({ page: "glossary" })}>
              {t("人物与术语", "Characters & terms")}
            </button>
            <button className="btn primary" disabled={!chapters.length} onClick={() => setBatching(true)}>
              {batch.running ? t("批量处理中…", "Batch running…") : t("批量处理…", "Batch…")}
            </button>
          </div>
        </div>
        {error && <div className="banner">{error}</div>}
        <div className="table">
          <div className="trow head">
            <span />
            <span>{t("章节", "Chapter")}</span>
            <span>{manual ? t("进度（检测 · 审查 · 去字 · 导出）", "Progress") : t("进度（检测 · 审查 · 识别 · 术语 · 初译 · 润色 · 去字 · 导出）", "Progress")}</span>
            <span>{t("状态", "Status")}</span>
            <span />
          </div>
          {chapters.map((c, i) => (
            <Row key={c.path} index={i} chapter={c} onChanged={load} manual={manual} />
          ))}
          {series && !chapters.length && <div className="gr muted">{t("这个文件夹里没有章节", "No chapters in this folder")}</div>}
        </div>
        {workSettings.state && !workSettings.state.saved && <WorkSetup work={workSettings} title={series?.title ?? ""} />}
        {batching && <BatchDialog chapters={chapters} manual={manual} onClose={() => setBatching(false)} onChanged={load} />}
      </div>
    </>
  );
}
