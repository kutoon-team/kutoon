import { useCallback, useEffect, useState } from "react";
import { api, follow, type EngineError } from "../api";
import type { ChapterSummary, SeriesState } from "../contract/series_state";
import { useT, type T } from "../i18n";
import { useApp } from "../state";
import { Bar, basename, percent, Topbar, useToast } from "../ui";
import { revealItemInDir } from "@tauri-apps/plugin-opener";

export const STEP_KEYS = ["detected", "reviewed", "ocr", "glossary", "draft", "polish", "clean", "exportedAt"] as const;

export function stepNames(t: T): string[] {
  return [t("检测", "Detect"), t("审查", "Review"), t("识别", "OCR"), t("术语", "Glossary"), t("初译", "Draft"), t("润色", "Polish"), t("去字", "Clean"), t("导出", "Export")];
}

/** How far a chapter is: the index of its first step not done (8 = all done). */
export function progressOf(c: ChapterSummary): number {
  const i = STEP_KEYS.findIndex((k) => !c[k]);
  return i < 0 ? STEP_KEYS.length : i;
}

function status(c: ChapterSummary, t: T): [string, string] {
  if (c.minorHit) return ["warn", t("内容检查未通过", "Content check failed")];
  if (!c.detected) return ["", t(`未开始 · ${c.images} 张`, `Not started · ${c.images} pages`)];
  if (!c.reviewed) return ["amber", t("待审查 · 需要你", "Needs your review")];
  if (c.pendingSfx > 0) return ["amber", t(`${c.pendingSfx} 个拟声词待确认`, `${c.pendingSfx} SFX to confirm`)];
  if (c.exportedAt) {
    const d = new Date(c.exportedAt);
    return ["ok", t(`已导出 · ${d.getMonth() + 1}-${d.getDate()}`, `Exported · ${d.toLocaleDateString()}`)];
  }
  return ["info", t(`下一步：${stepNames(t)[progressOf(c)]}`, `Next: ${stepNames(t)[progressOf(c)]}`)];
}

function Row({ index, chapter, onChanged }: { index: number; chapter: ChapterSummary; onChanged: () => void }) {
  const t = useT();
  const toast = useToast();
  const { openChapter, settings, work } = useApp();
  const [exporting, setExporting] = useState<number | null | undefined>(undefined);
  const at = progressOf(chapter);
  const [tone, label] = status(chapter, t);
  const exportIt = async () => {
    setExporting(null);
    try {
      const started = await api.exportChapter(chapter.path, settings.exportFormat, settings.exportQuality);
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
      <div className="pipe" title={stepNames(t).join(" · ")}>
        {STEP_KEYS.map((k, i) => (
          <i key={k} className={chapter[k] ? "d" : k === "glossary" && chapter.minorHit ? "x" : i === at && chapter.detected ? "r" : ""} />
        ))}
      </div>
      {exporting !== undefined ? <Bar value={exporting} /> : <span className={`pill ${tone}`}>{label}</span>}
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
  const [error, setError] = useState<string | null>(null);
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
          </div>
        </div>
        {error && <div className="banner">{error}</div>}
        <div className="table">
          <div className="trow head">
            <span />
            <span>{t("章节", "Chapter")}</span>
            <span>{t("进度（检测 · 审查 · 识别 · 术语 · 初译 · 润色 · 去字 · 导出）", "Progress")}</span>
            <span>{t("状态", "Status")}</span>
            <span />
          </div>
          {chapters.map((c, i) => (
            <Row key={c.path} index={i} chapter={c} onChanged={load} />
          ))}
          {series && !chapters.length && <div className="gr muted">{t("这个文件夹里没有章节", "No chapters in this folder")}</div>}
        </div>
      </div>
    </>
  );
}
