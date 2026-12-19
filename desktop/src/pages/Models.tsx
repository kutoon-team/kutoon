// Models the user downloads and then imports or links (the app never downloads them).
import { open } from "@tauri-apps/plugin-dialog";
import { openUrl, revealItemInDir } from "@tauri-apps/plugin-opener";
import { useCallback, useEffect, useState } from "react";
import { api, follow, WINDOWS, type Component as ComponentInfo, type EngineError, type Models as ModelsState } from "../api";
import type { JobStatus } from "../contract/job_status";
import type { HardwareState } from "../contract/hardware_state";

import { useT, type T } from "../i18n";
import { useApp } from "../state";
import { Bar, bytes, Modal, percent, useToast } from "../ui";

export type Tier = "high" | "standard" | "light";

export function tierNames(t: T): Record<Tier, string> {
  return { high: t("高性能", "High"), standard: t("标准", "Standard"), light: t("轻量", "Light") };
}

/** Components worth preparing on a tier (the required ones always are). */
export function recommendedIds(tier: Tier, models: ComponentInfo[]): Set<string> {
  const ids = new Set(models.filter((m) => !m.optional && m.supported).map((m) => m.id));
  const has = (id: string) => models.some((m) => m.id === id && m.supported);
  if (tier === "high") {
    if (has("hy-mt3-7b-q8")) ids.add("hy-mt3-7b-q8");
    if (has("flux2-klein-4b-4bit")) ids.add("flux2-klein-4b-4bit");
  } else if (tier === "standard" && has("hy-mt3-7b-q4")) ids.add("hy-mt3-7b-q4");
  return ids;
}

export function useModels() {
  const { ready } = useApp();
  const [state, setState] = useState<ModelsState | null>(null);
  const [hardware, setHardware] = useState<HardwareState | null>(null);
  const load = useCallback(async () => {
    if (!ready) return;
    const [m, h] = await Promise.all([api.models(), hardware ? Promise.resolve(hardware) : api.hardware()]);
    setState(m);
    setHardware(h);
  }, [ready, hardware]);
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);
  return { state, hardware, load, setState };
}

const mirror = (url: string) => url.replace("https://huggingface.co/", "https://hf-mirror.com/");

function StatePill({ c, job }: { c: ComponentInfo; job?: JobStatus | null }) {
  const t = useT();
  if (job) return <span className="pill info">{t(`校验中 ${percent(job) ?? 0}%`, `Checking ${percent(job) ?? 0}%`)}</span>;
  if (c.state === "ready") return <span className="pill ok">{c.linked ? t("已关联", "Linked") : t("已导入", "Imported")}</span>;
  if (c.state === "missing") return <span className="pill warn">{t("文件不见了", "Files missing")}</span>;
  if (!c.optional) return <span className="pill warn">{t("缺少", "Missing")}</span>;
  return <span className="pill">{t("未准备", "Not prepared")}</span>;
}

function ComponentRow({
  c,
  recommended,
  compact,
  onAttach,
  onRemove,
}: {
  c: ComponentInfo;
  recommended: boolean;
  compact?: boolean;
  onAttach: (c: ComponentInfo) => void;
  onRemove: (c: ComponentInfo) => void;
}) {
  const t = useT();
  const hf = c.source.startsWith("https://huggingface.co/");
  const files = c.files.map((f) => f.name);
  const fileList = files.length > 3 ? t(`整个仓库（${files.length} 个文件）`, `the whole repository (${files.length} files)`) : files.join("、");
  return (
    <div className="gr top">
      <div className="t">
        <div className="row">
          {c.title}
          {!c.optional ? <span className="pill">{t("必需", "Required")}</span> : recommended && <span className="pill accent">{t("推荐", "Recommended")}</span>}
        </div>
        <div className="links">
          <span className="mono selectable">{c.source.replace(/^https:\/\//, "")}</span>
          <a onClick={() => openUrl(c.source)}>{t("打开下载页", "Open page")}</a>
          <a onClick={() => navigator.clipboard.writeText(c.source)}>{t("复制", "Copy")}</a>
          {hf && <a onClick={() => openUrl(mirror(c.source))}>{t("国内镜像", "Mirror (China)")}</a>}
        </div>
        <div className="muted small">
          {t("文件：", "Files: ")}
          <span className="mono selectable">{fileList}</span>
          {c.size > 0 && ` · ${bytes(c.size)}`}
          {!compact && ` · ${c.license}`}
        </div>
        {c.location && c.state === "ready" && (
          <div className="muted small">
            → <span className="selectable">{c.location}</span> <a onClick={() => revealItemInDir(c.location!)}>{WINDOWS ? t("在资源管理器中显示", "Show") : t("在访达中显示", "Show")}</a>
          </div>
        )}
        {c.state === "missing" && <div className="small err">{t("关联的文件被移动或删除了，请重新关联", "The linked files were moved or deleted: link them again")}</div>}
      </div>
      <div className="acts">
        <StatePill c={c} />
        {c.state === "ready" ? (
          <button className="btn small ghost" onClick={() => onRemove(c)}>
            {c.linked ? t("取消关联", "Unlink") : t("删除", "Delete")}
          </button>
        ) : (
          <button className="btn small" onClick={() => onAttach(c)}>
            {t("导入或关联…", "Import or link…")}
          </button>
        )}
      </div>
    </div>
  );
}

/** Choose the downloaded files, import or link them, and check them. */
export function AttachDialog({ c, onClose, onDone }: { c: ComponentInfo; onClose: () => void; onDone: () => void }) {
  const t = useT();
  const [paths, setPaths] = useState<string[]>([]);
  const [mode, setMode] = useState<"import" | "link">("link");
  const [job, setJob] = useState<JobStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isRuntime = c.id === "llama.cpp";
  const manyFiles = c.files.length > 3;
  const pick = async (folder: boolean) => {
    const picked = await open({ directory: folder, multiple: !folder, title: c.title });
    if (!picked) return;
    setPaths(Array.isArray(picked) ? picked : [picked]);
    setError(null);
  };
  const run = async () => {
    setError(null);
    try {
      const done = await follow(await api.attachModel(c.id, paths, isRuntime && paths.some((p) => /\.(zip|tar\.gz)$/.test(p)) ? "import" : mode), setJob);
      if (done.state === "failed") setError(done.error?.message ?? t("出错了", "Failed"));
      else {
        onDone();
        onClose();
      }
    } catch (e) {
      setError((e as EngineError).message);
    } finally {
      setJob(null);
    }
  };
  return (
    <Modal
      title={c.title}
      subtitle={mode === "link" ? t("关联：文件留在原处，程序直接读取；移动或删除后需要重新关联", "Link: the files stay where they are") : t("导入：复制一份进程序的模型目录", "Import: a copy goes into the models folder")}
      onClose={onClose}
      footer={
        <>
          <span className="muted small grow">{t("选好后会按发布时的校验值检查文件，文件名不对也没关系", "Files are checked by content (sha256); names do not matter")}</span>
          <button className="btn" onClick={onClose}>
            {t("取消", "Cancel")}
          </button>
          <button className="btn primary" disabled={!paths.length || job !== null} onClick={run}>
            {mode === "link" ? t("关联", "Link") : t("导入", "Import")}
          </button>
        </>
      }
    >
      <div className="kv">
        <span>{t("需要的文件", "Files")}</span>
        <span className="mono selectable">
          {c.files.map((f) => (
            <div key={f.name}>
              {f.name}
              {f.size ? ` · ${bytes(f.size)}` : ""}
            </div>
          ))}
        </span>
        <span>{t("下载页", "Page")}</span>
        <span>
          <a onClick={() => openUrl(c.source)}>{c.source.replace(/^https:\/\//, "")}</a>
        </span>
      </div>
      {isRuntime && (
        <div className="note">{t("选下载的压缩包会解压导入；也可以关联已经解压好的文件夹（要是同一个版本）。", "Pick the downloaded archive to import it, or link an unpacked folder of the same build.")}</div>
      )}
      <div className="row">
        <span className="muted small">{t("方式", "Mode")}</span>
        <div className="seg">
          <button className={mode === "link" ? "on" : ""} onClick={() => setMode("link")}>
            {t("关联（不复制）", "Link")}
          </button>
          <button className={mode === "import" ? "on" : ""} onClick={() => setMode("import")}>
            {t("导入（复制一份）", "Import (copy)")}
          </button>
        </div>
      </div>
      <div className="col">
        <div className="row">
          {!manyFiles && (
            <button className="btn" onClick={() => pick(false)}>
              {t("选择文件…", "Choose files…")}
            </button>
          )}
          <button className="btn" onClick={() => pick(true)}>
            {t("选择文件夹…", "Choose a folder…")}
          </button>
        </div>
        {paths.map((p) => (
          <div key={p} className="mono selectable muted">
            {p}
          </div>
        ))}
      </div>
      {job && (
        <div className="row">
          <Bar value={percent(job)} />
          <span className="small nowrap">{percent(job) ?? 0}%</span>
        </div>
      )}
      {error && <div className="note warn selectable">{error}</div>}
    </Modal>
  );
}

export function ScanButton({ onDone, primary }: { onDone: () => void; primary?: boolean }) {
  const t = useT();
  const toast = useToast();
  const [job, setJob] = useState<JobStatus | null>(null);
  const scan = async () => {
    const folder = await open({ directory: true, title: t("选择放模型的文件夹", "Choose the folder with your models") });
    if (typeof folder !== "string") return;
    try {
      const done = await follow(await api.scanModels(folder, "link"), setJob);
      if (done.state === "failed") toast({ text: t("识别失败", "Scan failed"), detail: done.error?.message, error: true });
      onDone();
    } catch (e) {
      toast({ text: t("识别失败", "Scan failed"), detail: (e as EngineError).message, error: true });
    } finally {
      setJob(null);
    }
  };
  return (
    <button className={primary ? "btn primary" : "btn"} disabled={job !== null} onClick={scan}>
      {job ? t(`识别中 ${percent(job) ?? 0}%`, `Scanning ${percent(job) ?? 0}%`) : t("从文件夹识别…", "Find in a folder…")}
    </button>
  );
}

/** The whole list: llama.cpp, then every model of this platform. */
export function ModelList({
  models,
  tier,
  compact,
  onlyRecommended,
}: {
  models: ReturnType<typeof useModels>;
  tier: Tier;
  compact?: boolean;
  onlyRecommended?: boolean;
}) {
  const t = useT();
  const toast = useToast();
  const { state, load, setState } = models;
  const [attaching, setAttaching] = useState<ComponentInfo | null>(null);
  if (!state) return <div className="muted">{t("读取中…", "Loading…")}</div>;
  const recommended = recommendedIds(tier, state.models);
  const supported = state.models.filter((m) => m.supported && (!onlyRecommended || recommended.has(m.id) || m.state !== "none"));
  const order = (m: ComponentInfo) => (!m.optional ? 0 : recommended.has(m.id) ? 1 : 2);
  supported.sort((a, b) => order(a) - order(b));
  const remove = async (c: ComponentInfo) => {
    try {
      setState(await api.removeModel(c.id));
    } catch (e) {
      toast({ text: t("操作失败", "Failed"), detail: (e as EngineError).message, error: true });
    }
  };
  const runtimeNeeded = state.runtime && supported.some((m) => m.needsRuntime);
  return (
    <>
      <div className="group" style={compact ? { margin: 0 } : undefined}>
        {runtimeNeeded && <ComponentRow c={state.runtime!} recommended compact={compact} onAttach={setAttaching} onRemove={remove} />}
        {supported.map((c) => (
          <ComponentRow key={c.id} c={c} recommended={recommended.has(c.id)} compact={compact} onAttach={setAttaching} onRemove={remove} />
        ))}
      </div>
      {attaching && <AttachDialog c={attaching} onClose={() => setAttaching(null)} onDone={load} />}
    </>
  );
}
