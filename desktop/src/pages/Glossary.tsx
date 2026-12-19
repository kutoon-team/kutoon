// A work's shared data: characters, terms, forms of address, replacement rules, languages and
// lettering defaults. Edits are saved at once (and lock the entry against re-extraction).
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api, follow, post, type EngineError } from "../api";
import type { Glossary as GlossaryDoc, GlossaryState, GlossaryAddress, GlossaryCharacter, GlossaryTerm } from "../contract/glossary_state";
import type { JobStatus } from "../contract/job_status";
import type { SeriesRules } from "../contract/series_rules";
import type { ChapterSummary } from "../contract/series_state";
import type { WorkSettingsState } from "../contract/work_settings_state";
import { useT } from "../i18n";
import { useApp } from "../state";
import { Bar, basename, percent, Topbar, useToast } from "../ui";

type Section = "characters" | "terms" | "addresses" | "rules" | "work";

const newId = () => `u${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

/** A cell saved when it loses focus. */
function Cell({ value, onSave, placeholder, width }: { value: string; onSave: (v: string) => void; placeholder?: string; width?: number }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  return (
    <input
      type="text"
      value={text}
      placeholder={placeholder}
      style={width ? { width } : undefined}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => text.trim() !== value && onSave(text.trim())}
      onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
    />
  );
}

function Header({ title, hint, children }: { title: string; hint: string; children?: ReactNode }) {
  return (
    <div className="row" style={{ marginBottom: 12 }}>
      <div className="grow">
        <h2>{title}</h2>
        <div className="muted small">{hint}</div>
      </div>
      {children}
    </div>
  );
}

export function Glossary() {
  const t = useT();
  const toast = useToast();
  const { work, chapter: openChapter, ready, go } = useApp();
  const [section, setSection] = useState<Section>("characters");
  const [chapters, setChapters] = useState<ChapterSummary[]>([]);
  const [state, setState] = useState<GlossaryState | null>(null);
  const [rules, setRules] = useState<SeriesRules | null>(null);
  const [settings, setSettings] = useState<WorkSettingsState | null>(null);
  const [extracting, setExtracting] = useState<JobStatus | null | undefined>(undefined);
  const [from, setFrom] = useState<string>("");
  const anchor = openChapter ?? chapters[0]?.path ?? null; // any chapter of the work

  const load = useCallback(async () => {
    if (!work || !ready) return;
    const series = await api.series(work);
    setChapters(series.chapters);
    const path = openChapter ?? series.chapters[0]?.path;
    if (!path) return;
    const [g, r, w] = await Promise.all([
      post<GlossaryState>("/series/glossary", { path }),
      post<SeriesRules>("/series/rules", { path }),
      post<WorkSettingsState>("/series/settings", { path }),
    ]);
    setState(g);
    setRules(r);
    setSettings(w);
  }, [work, ready, openChapter]);
  useEffect(() => {
    load().catch((e: EngineError) => toast({ text: t("读不到作品数据", "Cannot read the work's data"), detail: e.message, error: true }));
  }, [load]); // eslint-disable-line react-hooks/exhaustive-deps

  const g = state?.glossary;
  const edit = async (ops: unknown[]) => {
    if (!g || !anchor) return;
    try {
      const next = await post<GlossaryDoc>("/series/glossary/edit", { path: anchor, baseRevision: g.revision, ops });
      setState((s) => (s ? { ...s, glossary: next } : s));
    } catch (e) {
      toast({ text: t("保存失败", "Could not save"), detail: (e as EngineError).message, error: true });
      load();
    }
  };
  const upsertCharacter = (c: GlossaryCharacter) => edit([{ op: "upsert", kind: "character", character: c }]);
  const upsertTerm = (x: GlossaryTerm) => edit([{ op: "upsert", kind: "term", term: x }]);
  const upsertAddress = (x: GlossaryAddress) => edit([{ op: "upsert", kind: "address", address: x }]);
  const remove = (kind: "character" | "term" | "address", id: string) => edit([{ op: "delete", kind, id }]);

  const extract = async () => {
    const path = from || openChapter || chapters.find((c) => c.reviewed && !c.glossary)?.path || chapters[0]?.path;
    if (!path) return;
    setExtracting(null);
    try {
      const done = await follow(await post<JobStatus>("/chapters/glossary", { path }), setExtracting);
      if (done.state === "failed") toast({ text: t("提取没有完成", "Extraction failed"), detail: done.error?.message, error: true });
      await load();
    } catch (e) {
      toast({ text: t("提取没有完成", "Extraction failed"), detail: (e as EngineError).message, error: true });
    } finally {
      setExtracting(undefined);
    }
  };

  const minorHits = Object.entries(g?.chapters ?? {}).filter(([, c]) => c.minor === "hit");
  const names = new Map((g?.characters ?? []).map((c) => [c.id, c.zh || c.ko]));
  const sections: [Section, string, number | null][] = [
    ["characters", t("人物", "Characters"), g?.characters.length ?? null],
    ["terms", t("术语", "Terms"), g?.terms.length ?? null],
    ["addresses", t("称呼", "Forms of address"), g?.addresses.length ?? null],
    ["rules", t("替换规则", "Replacement rules"), rules?.rules.length ?? null],
    ["work", t("语言与排版", "Language & lettering"), null],
  ];

  if (!work) return null;
  return (
    <>
      <Topbar>
        <a onClick={() => go({ page: "library" })}>{basename(work)}</a>›<b>{t("人物与术语", "Characters & terms")}</b>
      </Topbar>
      <div className="page">
        <div className="split">
          <nav className="subnav">
            {sections.map(([id, label, n]) => (
              <button key={id} className={id === section ? "on" : ""} onClick={() => setSection(id)}>
                <span>{label}</span>
                {n !== null && <span className="muted">{n}</span>}
              </button>
            ))}
            <div className="sep" />
            <div className="label">{t("从一话提取", "Extract from a chapter")}</div>
            <div style={{ padding: "0 8px" }} className="col">
              <select value={from} onChange={(e) => setFrom(e.target.value)}>
                <option value="">{openChapter ? t("当前这一话", "The open chapter") : t("下一话待提取的", "Next to extract")}</option>
                {chapters.map((c) => (
                  <option key={c.path} value={c.path}>
                    {c.title}
                    {c.glossary ? " ✓" : ""}
                  </option>
                ))}
              </select>
              <button className="btn small primary" disabled={extracting !== undefined} onClick={extract}>
                {extracting !== undefined ? t("提取中…", "Extracting…") : t("提取人物与术语", "Extract")}
              </button>
              {extracting !== undefined && <Bar value={percent(extracting)} />}
              <div className="muted small">{t("提取同时是翻译前的内容检查，完成后才能初译和润色。", "Extraction is also the content check before translating.")}</div>
            </div>
          </nav>
          <div className="sub-main">
            {minorHits.map(([key, c]) => (
              <div key={key} className="note warn" style={{ marginBottom: 12 }}>
                <b>{t(`${basename(key)} 命中未成年人内容检查，不会翻译。`, `${basename(key)} failed the minors check and will not be translated.`)}</b>
                {c.minorWho && <div>{t("涉及：", "Who: ")}{c.minorWho}</div>}
                {c.minorEvidence && <div className="small">{t("依据：", "Why: ")}{c.minorEvidence}</div>}
              </div>
            ))}
            {!g && <div className="muted">{t("读取中…", "Loading…")}</div>}
            {g && section === "characters" && (
              <section>
                <Header title={t("人物", "Characters")} hint={t("所有章节共用，初译和润色都按这里的译名。改过的条目不会被再次提取覆盖。", "Shared by every chapter; edited entries are kept by later extractions.")}>
                  <button className="btn primary" onClick={() => upsertCharacter({ id: newId(), ko: "", zh: "", gender: "unknown", role: "", aliases: [], firstChapter: "", locked: true })}>
                    {t("＋ 添加人物", "+ Add")}
                  </button>
                </Header>
                <table className="tbl">
                  <thead>
                    <tr>
                      <th style={{ width: 150 }}>{t("原名", "Source")}</th>
                      <th style={{ width: 150 }}>{t("译名", "Chinese")}</th>
                      <th style={{ width: 90 }}>{t("性别", "Gender")}</th>
                      <th>{t("说明", "Role")}</th>
                      <th style={{ width: 110 }}>{t("首次出现", "First seen")}</th>
                      <th style={{ width: 60 }} />
                    </tr>
                  </thead>
                  <tbody>
                    {g.characters.map((c) => (
                      <tr key={c.id}>
                        <td>
                          <Cell value={c.ko} onSave={(v) => upsertCharacter({ ...c, ko: v })} />
                        </td>
                        <td>
                          <Cell
                            value={c.zh}
                            onSave={(v) => {
                              upsertCharacter({ ...c, zh: v });
                              if (c.zh && v && c.zh !== v)
                                toast({ text: t(`译名改成了「${v}」`, `Renamed to “${v}”`), detail: t(`已有译文里的「${c.zh}」可以用「查找替换」（整部作品）一起改。`, `Use Find & replace (whole work) to update “${c.zh}” in existing translations.`) });
                            }}
                          />
                        </td>
                        <td>
                          <select value={c.gender} onChange={(e) => upsertCharacter({ ...c, gender: e.target.value as GlossaryCharacter["gender"] })}>
                            <option value="m">{t("男", "Male")}</option>
                            <option value="f">{t("女", "Female")}</option>
                            <option value="unknown">{t("未知", "Unknown")}</option>
                          </select>
                        </td>
                        <td>
                          <Cell value={c.role ?? ""} onSave={(v) => upsertCharacter({ ...c, role: v })} />
                        </td>
                        <td className="muted small">{c.firstChapter ? basename(c.firstChapter) : ""}</td>
                        <td>
                          <button className="btn small ghost danger" onClick={() => remove("character", c.id)}>
                            {t("删除", "Delete")}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {!g.characters.length && <div className="muted" style={{ marginTop: 12 }}>{t("还没有人物：从一话提取，或手动添加。", "No characters yet: extract from a chapter or add them.")}</div>}
              </section>
            )}
            {g && section === "terms" && (
              <section>
                <Header title={t("术语", "Terms")} hint={t("地点、组织、物品、头衔等固定译法。", "Places, organisations, items, titles…")}>
                  <button className="btn primary" onClick={() => upsertTerm({ id: newId(), ko: "", zh: "", type: "other", firstChapter: "", locked: true })}>
                    {t("＋ 添加术语", "+ Add")}
                  </button>
                </Header>
                <table className="tbl">
                  <thead>
                    <tr>
                      <th style={{ width: 180 }}>{t("原文", "Source")}</th>
                      <th style={{ width: 180 }}>{t("译法", "Chinese")}</th>
                      <th style={{ width: 110 }}>{t("类型", "Type")}</th>
                      <th />
                      <th style={{ width: 60 }} />
                    </tr>
                  </thead>
                  <tbody>
                    {g.terms.map((x) => (
                      <tr key={x.id}>
                        <td>
                          <Cell value={x.ko} onSave={(v) => upsertTerm({ ...x, ko: v })} />
                        </td>
                        <td>
                          <Cell value={x.zh} onSave={(v) => upsertTerm({ ...x, zh: v })} />
                        </td>
                        <td>
                          <select value={x.type} onChange={(e) => upsertTerm({ ...x, type: e.target.value as GlossaryTerm["type"] })}>
                            <option value="place">{t("地点", "Place")}</option>
                            <option value="org">{t("组织", "Organisation")}</option>
                            <option value="item">{t("物品", "Item")}</option>
                            <option value="title">{t("头衔", "Title")}</option>
                            <option value="other">{t("其他", "Other")}</option>
                          </select>
                        </td>
                        <td className="muted small">{x.firstChapter ? basename(x.firstChapter) : ""}</td>
                        <td>
                          <button className="btn small ghost danger" onClick={() => remove("term", x.id)}>
                            {t("删除", "Delete")}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
            {g && section === "addresses" && (
              <section>
                <Header title={t("称呼", "Forms of address")} hint={t("谁当面怎么叫谁，例如「美度 → 老板：사장님 = 老板」。由提取自动生成，也可以改。", "Who calls whom what; filled by extraction, editable.")}>
                  <button
                    className="btn primary"
                    disabled={g.characters.length < 1}
                    onClick={() => upsertAddress({ id: newId(), fromId: g.characters[0].id, toId: g.characters[0].id, ko: "", zh: "", locked: true })}
                  >
                    {t("＋ 添加称呼", "+ Add")}
                  </button>
                </Header>
                <table className="tbl">
                  <thead>
                    <tr>
                      <th style={{ width: 140 }}>{t("谁", "Who")}</th>
                      <th style={{ width: 140 }}>{t("对谁", "To whom")}</th>
                      <th>{t("原文", "Source")}</th>
                      <th>{t("译法", "Chinese")}</th>
                      <th style={{ width: 60 }} />
                    </tr>
                  </thead>
                  <tbody>
                    {g.addresses.map((x) => (
                      <tr key={x.id}>
                        {(["fromId", "toId"] as const).map((k) => (
                          <td key={k}>
                            <select value={x[k]} onChange={(e) => upsertAddress({ ...x, [k]: e.target.value })}>
                              {g.characters.map((c) => (
                                <option key={c.id} value={c.id}>
                                  {names.get(c.id)}
                                </option>
                              ))}
                            </select>
                          </td>
                        ))}
                        <td>
                          <Cell value={x.ko} onSave={(v) => upsertAddress({ ...x, ko: v })} />
                        </td>
                        <td>
                          <Cell value={x.zh} onSave={(v) => upsertAddress({ ...x, zh: v })} />
                        </td>
                        <td>
                          <button className="btn small ghost danger" onClick={() => remove("address", x.id)}>
                            {t("删除", "Delete")}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
            {section === "rules" && rules && anchor && <Rules rules={rules} anchor={anchor} onSaved={setRules} />}
            {section === "work" && settings && anchor && <WorkSection state={settings} anchor={anchor} onSaved={setSettings} />}
          </div>
        </div>
      </div>
    </>
  );
}

function Rules({ rules, anchor, onSaved }: { rules: SeriesRules; anchor: string; onSaved: (r: SeriesRules) => void }) {
  const t = useT();
  const toast = useToast();
  const list = rules.rules ?? [];
  const save = async (next: typeof list) => {
    try {
      onSaved(await post<SeriesRules>("/series/rules/edit", { path: anchor, baseRevision: rules.revision ?? 0, rules: next }));
    } catch (e) {
      toast({ text: t("保存失败", "Could not save"), detail: (e as EngineError).message, error: true });
    }
  };
  return (
    <section>
      <Header title={t("替换规则", "Replacement rules")} hint={t("润色后的译文按顺序套用，例如固定某个口头禅的写法。", "Applied to polished translations in order (e.g. a catchphrase).")}>
        <button className="btn primary" onClick={() => save([...list, { find: t("查找", "find"), replace: "", regex: false, enabled: true }])}>
          {t("＋ 添加规则", "+ Add")}
        </button>
      </Header>
      <table className="tbl">
        <thead>
          <tr>
            <th style={{ width: 50 }}>{t("启用", "On")}</th>
            <th>{t("查找", "Find")}</th>
            <th>{t("替换为", "Replace with")}</th>
            <th style={{ width: 70 }}>{t("正则", "Regex")}</th>
            <th style={{ width: 60 }} />
          </tr>
        </thead>
        <tbody>
          {list.map((r, i) => {
            const set = (change: Partial<typeof r>) => save(list.map((x, j) => (j === i ? { ...x, ...change } : x)));
            return (
              <tr key={i}>
                <td>
                  <input type="checkbox" checked={r.enabled ?? true} onChange={(e) => set({ enabled: e.target.checked })} />
                </td>
                <td>
                  <Cell value={r.find} onSave={(v) => v && set({ find: v })} />
                </td>
                <td>
                  <Cell value={r.replace ?? ""} onSave={(v) => set({ replace: v })} />
                </td>
                <td>
                  <input type="checkbox" checked={r.regex ?? false} onChange={(e) => set({ regex: e.target.checked })} />
                </td>
                <td>
                  <button className="btn small ghost danger" onClick={() => save(list.filter((_, j) => j !== i))}>
                    {t("删除", "Delete")}
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

type Category = "dialogue" | "caption" | "sfx";

function WorkSection({ state, anchor, onSaved }: { state: WorkSettingsState; anchor: string; onSaved: (s: WorkSettingsState) => void }) {
  const t = useT();
  const toast = useToast();
  const s = state.settings;
  const call = async (url: string, body: object) => {
    try {
      onSaved(await post<WorkSettingsState>(url, { path: anchor, baseRevision: s.revision ?? 0, ...body }));
    } catch (e) {
      toast({ text: t("保存失败", "Could not save"), detail: (e as EngineError).message, error: true });
    }
  };
  const defaults = s.typesetDefaults ?? {};
  const setDefault = (cat: Category, key: string, value: unknown) => {
    const current = { ...((defaults as unknown as Record<string, Record<string, unknown> | undefined>)[cat] ?? {}) };
    if (value === null || value === "") delete current[key];
    else current[key] = value;
    call("/series/typeset-defaults/edit", { typesetDefaults: { ...defaults, [cat]: current } });
  };
  const cats: [Category, string][] = [
    ["dialogue", t("对白", "Dialogue")],
    ["caption", t("旁白", "Captions")],
    ["sfx", t("拟声词", "SFX")],
  ];
  return (
    <section>
      <Header title={t("语言", "Languages")} hint={t("这部作品的原文语言和译成的中文。", "The comic's language and the Chinese it is translated into.")} />
      <div className="group">
        <div className="gr">
          <div className="t">{t("漫画语言", "Comic language")}</div>
          <div className="seg">
            {state.sources.map((o) => (
              <button key={o.code} disabled={!o.supported} className={o.code === s.sourceLanguage ? "on" : ""} onClick={() => call("/series/settings/edit", { sourceLanguage: o.code, targetLanguage: s.targetLanguage })}>
                {o.name}
              </button>
            ))}
          </div>
        </div>
        <div className="gr">
          <div className="t">
            <div>{t("译成", "Into")}</div>
            <div className="muted small">{t("改成繁体或简体后，已有译文在导出时按新的写法转换。", "Existing translations follow the new script.")}</div>
          </div>
          <div className="seg">
            {state.targets.map((o) => (
              <button key={o.code} disabled={!o.supported} className={o.code === s.targetLanguage ? "on" : ""} onClick={() => call("/series/settings/edit", { sourceLanguage: s.sourceLanguage, targetLanguage: o.code })}>
                {o.name}
              </button>
            ))}
          </div>
        </div>
      </div>
      <Header title={t("排版默认（本作品）", "Lettering defaults (this work)")} hint={t("所有没单独调过的文本都按这里排；单个文本在编辑器「排字」里调。空白 = 自动。", "Every text not adjusted by hand follows these; blank = automatic.")} />
      <table className="tbl">
        <thead>
          <tr>
            <th style={{ width: 110 }} />
            <th>{t("字号上限（页宽比例）", "Largest size (share of width)")}</th>
            <th>{t("描边颜色", "Outline")}</th>
            <th>{t("描边粗细", "Outline width")}</th>
            <th>{t("行距", "Line spacing")}</th>
          </tr>
        </thead>
        <tbody>
          {cats.map(([cat, label]) => {
            const d = ((defaults as unknown as Record<string, Record<string, number | string | null> | undefined>)[cat] ?? {}) as Record<string, number | string | null>;
            const num = (key: string, step: number, scale = 1) => (
              <input
                type="number"
                step={step}
                placeholder={t("自动", "auto")}
                defaultValue={d[key] != null ? Number(d[key]) * scale : ""}
                onBlur={(e) => setDefault(cat, key, e.target.value === "" ? null : Number(e.target.value) / scale)}
                style={{ width: 90 }}
              />
            );
            return (
              <tr key={cat}>
                <td>
                  <b>{label}</b>
                </td>
                <td>{cat === "dialogue" ? <>{num("sizeRatio", 0.1, 100)} %</> : <span className="muted">—</span>}</td>
                <td>
                  <select value={(d.strokeColor as string) ?? ""} onChange={(e) => setDefault(cat, "strokeColor", e.target.value || null)}>
                    <option value="">{t("自动", "Auto")}</option>
                    <option value="none">{t("无", "None")}</option>
                    <option value="#FFFFFF">{t("白边", "White")}</option>
                    <option value="#141414">{t("黑边", "Black")}</option>
                  </select>
                </td>
                <td>{num("strokeWidth", 0.01)}</td>
                <td>{num("lineSpacing", 0.05)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
