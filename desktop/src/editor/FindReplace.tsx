// ⌘F: find text in this chapter or the whole work, and replace the matches you keep ticked.
import { useMemo, useState, type ReactNode } from "react";
import { api, post, type EngineError } from "../api";
import type { ChapterRegions, ChapterState } from "../contract/chapter_state";
import { useT } from "../i18n";
import { Modal, useToast } from "../ui";
import type { ChapterApi, Op, Region } from "./chapter";

type Field = "translation" | "draftText" | "sourceText";

interface Match {
  path: string;
  chapter: string;
  revision: number;
  id: string;
  number: number;
  text: string;
}

function pattern(find: string, regex: boolean): RegExp | null {
  if (!find) return null;
  try {
    return new RegExp(regex ? find : find.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g");
  } catch {
    return null;
  }
}

export function FindReplace({ chapter, work, title, onClose, onSelect }: { chapter: ChapterApi; work: string | null; title: string; onClose: () => void; onSelect: (id: string) => void }) {
  const t = useT();
  const toast = useToast();
  const [find, setFind] = useState("");
  const [replace, setReplace] = useState("");
  const [field, setField] = useState<Field>("translation");
  const [scope, setScope] = useState<"chapter" | "work">("chapter");
  const [regex, setRegex] = useState(false);
  const [others, setOthers] = useState<Match[] | null>(null);
  const [skip, setSkip] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const re = pattern(find, regex);

  const here: Match[] = useMemo(() => {
    if (!re) return [];
    return chapter.regions
      .map((r, i) => ({ r, i }))
      .filter(({ r }) => (r[field] ?? "").search(re) >= 0)
      .map(({ r, i }) => ({ path: chapter.path, chapter: title, revision: chapter.doc?.revision ?? 0, id: r.id, number: i + 1, text: r[field] ?? "" }));
  }, [chapter.regions, chapter.doc, chapter.path, field, re?.source, title]); // eslint-disable-line react-hooks/exhaustive-deps

  const searchWork = async () => {
    if (!work || !re) return;
    setBusy(true);
    try {
      const series = await api.series(work);
      const found: Match[] = [];
      for (const c of series.chapters.filter((c) => c.detected && c.path !== chapter.path)) {
        const s = await post<ChapterState>("/chapters/state", { path: c.path });
        s.regions.regions.forEach((r: Region, i: number) => {
          if ((r[field] ?? "").search(re) >= 0) found.push({ path: c.path, chapter: c.title, revision: s.regions.revision, id: r.id, number: i + 1, text: r[field] ?? "" });
        });
      }
      setOthers(found);
    } catch (e) {
      toast({ text: t("搜索失败", "Search failed"), detail: (e as EngineError).message, error: true });
    } finally {
      setBusy(false);
    }
  };

  const matches = scope === "work" ? [...here, ...(others ?? [])] : here;
  const key = (m: Match) => `${m.path}#${m.id}`;
  const kept = matches.filter((m) => !skip.has(key(m)));

  const run = async (list: Match[]) => {
    if (!re || !list.length) return;
    setBusy(true);
    try {
      const byPath = new Map<string, Match[]>();
      list.forEach((m) => byPath.set(m.path, [...(byPath.get(m.path) ?? []), m]));
      let count = 0;
      for (const [path, ms] of byPath) {
        const ops = ms.map((m) => ({ op: "update", id: m.id, [field]: m.text.replace(re, replace) }) as Op);
        if (path === chapter.path) await chapter.send(ops);
        else await post<ChapterRegions>("/chapters/regions/edit", { path, baseRevision: ms[0].revision, ops });
        count += ms.length;
      }
      toast({ text: t(`已替换 ${count} 处`, `${count} replaced`) });
      setOthers(null);
      setSkip(new Set());
      if (scope === "work") await searchWork();
    } catch (e) {
      toast({ text: t("替换失败", "Replace failed"), detail: (e as EngineError).message, error: true });
    } finally {
      setBusy(false);
    }
  };

  const highlight = (text: string) => {
    if (!re) return text;
    const parts: ReactNode[] = [];
    let last = 0;
    for (const m of text.matchAll(re)) {
      if (m.index === undefined || !m[0]) break;
      parts.push(text.slice(last, m.index), <span key={m.index} className="hl">{m[0]}</span>);
      last = m.index + m[0].length;
    }
    parts.push(text.slice(last));
    return parts;
  };

  return (
    <Modal
      wide
      title={t("查找替换", "Find & replace")}
      onClose={onClose}
      footer={
        <>
          <span className="muted small grow">{t(`${matches.length} 处 · 已选 ${kept.length}`, `${matches.length} found · ${kept.length} selected`)}</span>
          <button className="btn" disabled={busy || !kept.length} onClick={() => run(kept)}>
            {t("替换选中的", "Replace selected")}
          </button>
          <button className="btn primary" disabled={busy || !matches.length} onClick={() => run(matches)}>
            {t("全部替换", "Replace all")}
          </button>
        </>
      }
    >
      <div className="grid2">
        <div className="ctrl">
          <label>{t("查找", "Find")}</label>
          <input type="text" autoFocus value={find} onChange={(e) => (setFind(e.target.value), setOthers(null))} onKeyDown={(e) => e.stopPropagation()} />
        </div>
        <div className="ctrl">
          <label>{t("替换为", "Replace with")}</label>
          <input type="text" value={replace} onChange={(e) => setReplace(e.target.value)} onKeyDown={(e) => e.stopPropagation()} />
        </div>
      </div>
      <div className="row wrap">
        <span className="muted small">{t("范围", "Scope")}</span>
        <div className="seg">
          <button className={scope === "chapter" ? "on" : ""} onClick={() => setScope("chapter")}>
            {t("本话", "This chapter")}
          </button>
          <button className={scope === "work" ? "on" : ""} disabled={!work} onClick={() => setScope("work")}>
            {t("整部作品", "Whole work")}
          </button>
        </div>
        <span className="muted small">{t("在", "In")}</span>
        <div className="seg">
          {(
            [
              ["translation", t("译文", "Translation")],
              ["draftText", t("初译", "Draft")],
              ["sourceText", t("原文", "Source")],
            ] as [Field, string][]
          ).map(([f, label]) => (
            <button key={f} className={f === field ? "on" : ""} onClick={() => (setField(f), setOthers(null))}>
              {label}
            </button>
          ))}
        </div>
        <label className="check">
          <input type="checkbox" checked={regex} onChange={(e) => setRegex(e.target.checked)} /> {t("正则表达式", "Regex")}
        </label>
        {scope === "work" && (
          <button className="btn small" disabled={busy || !re} onClick={searchWork}>
            {others ? t("重新搜索其它话", "Search again") : t("搜索其它话", "Search the other chapters")}
          </button>
        )}
      </div>
      {find && !re && <div className="note warn">{t("正则表达式有误", "Invalid regular expression")}</div>}
      {matches.length > 0 && (
        <table className="tbl">
          <thead>
            <tr>
              <th style={{ width: 36 }} />
              <th style={{ width: 90 }}>{t("章节", "Chapter")}</th>
              <th style={{ width: 50 }}>#</th>
              <th>{t("匹配", "Match")}</th>
              <th>{t("替换后", "After")}</th>
            </tr>
          </thead>
          <tbody>
            {matches.slice(0, 300).map((m) => (
              <tr key={key(m)} onDoubleClick={() => m.path === chapter.path && onSelect(m.id)}>
                <td>
                  <input
                    type="checkbox"
                    checked={!skip.has(key(m))}
                    onChange={(e) =>
                      setSkip((s) => {
                        const n = new Set(s);
                        if (e.target.checked) n.delete(key(m));
                        else n.add(key(m));
                        return n;
                      })
                    }
                  />
                </td>
                <td className="small">{m.chapter}</td>
                <td className="muted">{m.number}</td>
                <td>{highlight(m.text)}</td>
                <td className="muted">{re ? m.text.replace(re, replace) : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Modal>
  );
}
