import { getCurrentWebview } from "@tauri-apps/api/webview";
import { open } from "@tauri-apps/plugin-dialog";
import { useEffect, useState } from "react";
import { api, type EngineError } from "../api";
import type { SeriesState } from "../contract/series_state";
import { useT } from "../i18n";
import { useApp } from "../state";
import { basename, Bar, Icon, Topbar, useToast } from "../ui";

/** Opens a folder as a work, or as one chapter of it (a folder with images directly inside). */
export function useOpenFolder() {
  const t = useT();
  const toast = useToast();
  const { openWork, openChapter } = useApp();
  return async (path: string, asChapter: boolean) => {
    try {
      const series = await api.series(path);
      const folder = path.replace(/[\\/]+$/, "");
      const chapter = series.chapters.find((c) => c.path === folder || c.path.replace(/[\\/]raw$/, "") === folder);
      if (asChapter && chapter) openChapter(chapter.path, series.seriesRoot);
      else if (!series.chapters.length) toast({ text: t("这个文件夹里没有图片", "No images in this folder"), detail: path, error: true });
      else openWork(series.seriesRoot);
    } catch (e) {
      toast({ text: t("打不开这个文件夹", "Cannot open this folder"), detail: (e as EngineError).message, error: true });
    }
  };
}

function WorkCard({ path }: { path: string }) {
  const t = useT();
  const { openWork, ready } = useApp();
  const [series, setSeries] = useState<SeriesState | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    if (ready) api.series(path).then(setSeries, () => setGone(true));
  }, [path, ready]);
  const chapters = series?.chapters ?? [];
  const exported = chapters.filter((c) => c.exportedAt).length;
  const first = chapters[0];
  return (
    <button className="work-card" onClick={() => openWork(path)} disabled={gone} title={path}>
      <div className="cv" style={first ? { backgroundImage: `url("${api.imageUrl(first.path, 0)}")` } : undefined} />
      <div className="meta">
        <b className="ellipsis">{series?.title ?? basename(path)}</b>
        <span className="muted small">
          {gone
            ? t("文件夹不在了", "Folder not found")
            : series
              ? t(`${chapters.length} 话 · ${exported} 已导出`, `${chapters.length} chapters · ${exported} exported`)
              : "…"}
        </span>
        {series && <Bar value={chapters.length ? (100 * exported) / chapters.length : 0} />}
      </div>
    </button>
  );
}

export function Home() {
  const t = useT();
  const { settings, ready } = useApp();
  const openFolder = useOpenFolder();
  const pick = async (asChapter: boolean) => {
    const path = await open({ directory: true, title: asChapter ? t("选择一话的文件夹", "Choose a chapter folder") : t("选择作品文件夹", "Choose the work's folder") });
    if (typeof path === "string") openFolder(path, asChapter);
  };
  useEffect(() => {
    const off = getCurrentWebview().onDragDropEvent((e) => {
      if (e.payload.type === "drop" && e.payload.paths[0]) openFolder(e.payload.paths[0], false);
    });
    return () => {
      off.then((f) => f());
    };
  }, [openFolder]);

  return (
    <>
      <Topbar>
        <b>{t("开始", "Start")}</b>
      </Topbar>
      <div className="page">
        <div className="home">
          <h1>{t("开始", "Start")}</h1>
          <div className="open-tiles">
            <button className="tile" disabled={!ready} onClick={() => pick(false)}>
              <div className="ic">
                <Icon name="folder" />
              </div>
              <div>
                <b>{t("打开作品…", "Open a work…")}</b>
                <div className="muted small">{t("选一部漫画的文件夹（每话一个子文件夹），可以批量处理", "A comic's folder with one subfolder per chapter; batch processing")}</div>
              </div>
            </button>
            <button className="tile" disabled={!ready} onClick={() => pick(true)}>
              <div className="ic">
                <Icon name="page" />
              </div>
              <div>
                <b>{t("打开一话…", "Open a chapter…")}</b>
                <div className="muted small">{t("只处理一个章节文件夹", "Just one chapter folder")}</div>
              </div>
            </button>
          </div>
          {settings.recent.length > 0 ? (
            <>
              <h2>{t("最近的作品", "Recent works")}</h2>
              <div className="cards">
                {settings.recent.map((p) => (
                  <WorkCard key={p} path={p} />
                ))}
              </div>
            </>
          ) : (
            <div className="empty">
              <div>
                <div className="art" />
                <h2>{t("还没有打开过作品", "No work opened yet")}</h2>
                <p className="muted">{t("选一部漫画的文件夹开始。", "Choose a comic's folder to begin.")}</p>
              </div>
            </div>
          )}
          <div className="muted small">{t("提示：把文件夹直接拖进窗口也能打开。", "Tip: drop a folder on the window to open it.")}</div>
        </div>
      </div>
    </>
  );
}
