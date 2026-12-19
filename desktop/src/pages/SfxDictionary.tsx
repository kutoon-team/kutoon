// The Korean SFX dictionary shared by every work: renderings the user chose come first.
import { useCallback, useEffect, useMemo, useState } from "react";
import { post, type EngineError } from "../api";
import type { SfxDictionaryState } from "../contract/sfx_dictionary_state";
import { useT } from "../i18n";
import { useApp } from "../state";
import { Topbar, useToast } from "../ui";

export function useSfxDictionary() {
  const { ready } = useApp();
  const toast = useToast();
  const t = useT();
  const [state, setState] = useState<SfxDictionaryState | null>(null);
  const load = useCallback(() => {
    if (ready) post<SfxDictionaryState>("/sfx/dictionary", { language: "ko" }).then(setState, () => undefined);
  }, [ready]);
  useEffect(load, [load]);
  const edit = async (ops: unknown[]) => {
    if (!state) return;
    try {
      setState(await post<SfxDictionaryState>("/sfx/dictionary/edit", { language: "ko", baseRevision: state.revision, ops }));
    } catch (e) {
      toast({ text: t("保存失败", "Could not save"), detail: (e as EngineError).message, error: true });
      load();
    }
  };
  return { state, edit };
}

export function SfxDictionary() {
  const t = useT();
  const { state, edit } = useSfxDictionary();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "user" | "builtin">("all");
  const [draft, setDraft] = useState({ ko: "", zh: "", meaning: "" });
  const entries = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (state?.entries ?? []).filter((e) => (filter === "all" || e.origin === filter) && (!q || [e.ko, e.zh, e.meaning].some((s) => s.toLowerCase().includes(q))));
  }, [state, query, filter]);
  const counts = { all: state?.entries.length ?? 0, user: state?.entries.filter((e) => e.origin === "user").length ?? 0, builtin: state?.entries.filter((e) => e.origin === "builtin").length ?? 0 };
  const add = () => {
    if (!draft.ko.trim() || !draft.zh.trim()) return;
    edit([{ op: "upsert", ko: draft.ko.trim(), zh: draft.zh.trim(), meaning: draft.meaning.trim() }]);
    setDraft({ ko: "", zh: "", meaning: "" });
  };
  return (
    <>
      <Topbar>
        <b>{t("拟声词表", "SFX dictionary")}</b>
      </Topbar>
      <div className="page">
        <div className="home" style={{ maxWidth: 1000 }}>
          <div>
            <h1>{t("韩语拟声词表", "Korean SFX dictionary")}</h1>
            <div className="muted small">{t("所有韩漫共用；一个拟声词可以有多个译法，你选过的排在前面。", "Shared by every Korean comic; a word may have several renderings, yours first.")}</div>
          </div>
          <div className="row">
            <input type="search" className="grow" placeholder={t("搜索韩文 / 中文 / 含义", "Search Korean / Chinese / meaning")} value={query} onChange={(e) => setQuery(e.target.value)} />
            <div className="seg">
              {(
                [
                  ["all", t("全部", "All")],
                  ["user", t("我加的", "Mine")],
                  ["builtin", t("内置", "Built-in")],
                ] as const
              ).map(([k, label]) => (
                <button key={k} className={k === filter ? "on" : ""} onClick={() => setFilter(k)}>
                  {label} {counts[k]}
                </button>
              ))}
            </div>
          </div>
          <div className="row">
            <input type="text" placeholder={t("韩文", "Korean")} value={draft.ko} onChange={(e) => setDraft({ ...draft, ko: e.target.value })} style={{ width: 130 }} />
            <input type="text" placeholder={t("中文译法", "Chinese")} value={draft.zh} onChange={(e) => setDraft({ ...draft, zh: e.target.value })} style={{ width: 150 }} />
            <input type="text" className="grow" placeholder={t("含义（可选）", "Meaning (optional)")} value={draft.meaning} onChange={(e) => setDraft({ ...draft, meaning: e.target.value })} onKeyDown={(e) => e.key === "Enter" && add()} />
            <button className="btn primary" disabled={!draft.ko.trim() || !draft.zh.trim()} onClick={add}>
              {t("添加", "Add")}
            </button>
          </div>
          <table className="tbl">
            <thead>
              <tr>
                <th style={{ width: 140 }}>{t("韩文", "Korean")}</th>
                <th style={{ width: 160 }}>{t("中文译法", "Chinese")}</th>
                <th>{t("含义", "Meaning")}</th>
                <th style={{ width: 80 }}>{t("来源", "Source")}</th>
                <th style={{ width: 70 }} />
              </tr>
            </thead>
            <tbody>
              {entries.slice(0, 500).map((e) => (
                <tr key={`${e.ko}|${e.zh}`}>
                  <td>
                    <b>{e.ko}</b>
                  </td>
                  <td>{e.zh}</td>
                  <td className="muted">{e.meaning}</td>
                  <td>
                    <span className={e.origin === "user" ? "pill accent" : "pill"}>{e.origin === "user" ? t("我加的", "Mine") : t("内置", "Built-in")}</span>
                  </td>
                  <td>
                    <button className="btn small ghost danger" title={e.origin === "builtin" ? t("隐藏这个内置译法", "Hide this built-in rendering") : undefined} onClick={() => edit([{ op: "delete", ko: e.ko, zh: e.zh }])}>
                      {e.origin === "builtin" ? t("隐藏", "Hide") : t("删除", "Delete")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {entries.length > 500 && <div className="muted small">{t(`只显示前 500 条，共 ${entries.length} 条；用搜索缩小范围。`, `Showing 500 of ${entries.length}; search to narrow.`)}</div>}
        </div>
      </div>
    </>
  );
}
