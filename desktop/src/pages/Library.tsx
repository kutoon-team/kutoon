import { open } from "@tauri-apps/plugin-dialog";
import { useCallback, useEffect, useState } from "react";
import { api, follow, type EngineError } from "../api";
import type { ChapterSummary, SeriesState } from "../contract/series_state";
import { useT, type Key } from "../i18n";

const LAST_WORK = "kutoon.lastWork";

const STEPS: [keyof ChapterSummary, Key][] = [
  ["detected", "stepDetected"],
  ["reviewed", "stepReviewed"],
  ["ocr", "stepOcr"],
  ["glossary", "stepGlossary"],
  ["draft", "stepDraft"],
  ["polish", "stepPolish"],
  ["clean", "stepClean"],
];

function ChapterRow({ chapter, onExported }: { chapter: ChapterSummary; onExported: () => void }) {
  const t = useT();
  const [progress, setProgress] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const exportIt = async () => {
    setError(null);
    try {
      const started = await api.exportChapter(chapter.path);
      const done = await follow(started.job, (job) => setProgress(job.total ? `${job.done}/${job.total}` : "…"));
      if (done.state === "failed") setError(done.error?.message ?? t("error"));
      onExported();
    } catch (e) {
      setError((e as EngineError).message);
    } finally {
      setProgress(null);
    }
  };
  return (
    <li className="chapter">
      <div className="chapter-main">
        <div className="chapter-title">{chapter.title}</div>
        <div className="muted">
          {chapter.images} {t("images")} · {chapter.regions} {t("regions")}
          {chapter.pendingSfx > 0 && ` · ${chapter.pendingSfx} ${t("pendingSfx")}`}
        </div>
        {chapter.minorHit && <div className="warn">{t("minorHit")}</div>}
        {error && <div className="warn">{error}</div>}
      </div>
      <div className="steps">
        {STEPS.map(([field, label]) => (
          <span key={field} className={chapter[field] ? "step done" : "step"}>
            {t(label)}
          </span>
        ))}
      </div>
      <div className="chapter-actions">
        {chapter.exportedAt && <span className="muted">{t("exported")}</span>}
        <button disabled={!chapter.clean || progress !== null} onClick={exportIt}>
          {progress !== null ? `${t("exporting")} ${progress}` : t("exportChapter")}
        </button>
      </div>
    </li>
  );
}

export function Library({ ready }: { ready: boolean }) {
  const t = useT();
  const [work, setWork] = useState<string | null>(() => localStorage.getItem(LAST_WORK));
  const [series, setSeries] = useState<SeriesState | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!work || !ready) return;
    try {
      setSeries(await api.series(work));
      setError(null);
    } catch (e) {
      setError((e as EngineError).message);
    }
  }, [work, ready]);

  useEffect(() => {
    load();
  }, [load]);

  const choose = async () => {
    const picked = await open({ directory: true, multiple: false, title: t("openWork") });
    if (typeof picked === "string") {
      localStorage.setItem(LAST_WORK, picked);
      setWork(picked);
    }
  };

  return (
    <section className="page">
      <header className="page-header">
        <h1>{series?.title ?? t("library")}</h1>
        <button className="primary" onClick={choose}>
          {t("openWork")}
        </button>
      </header>
      {error && <div className="banner error">{error}</div>}
      {!series ? (
        <div className="empty">
          <h2>{t("noWork")}</h2>
          <p className="muted">{t("openWorkHint")}</p>
        </div>
      ) : (
        <>
          <h2 className="section-title">
            {t("chapters")} · {series.chapters.length}
          </h2>
          <ul className="chapters">
            {series.chapters.map((c) => (
              <ChapterRow key={c.path} chapter={c} onExported={load} />
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
