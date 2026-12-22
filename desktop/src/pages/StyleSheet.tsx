// 排版样式 and 排版规则: a work's style sheet, edited with a live preview on its own pages.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api, post, renderSlice, type EngineError } from "../api";
import type { ChapterState } from "../contract/chapter_state";
import type { FontsState } from "../contract/fonts_state";
import { boxOf, sliceAt, type Region } from "../editor/chapter";
import { useT } from "../i18n";
import { useApp } from "../state";
import {
  BUILTIN,
  BUILTIN_FONTS,
  colorOf,
  isSfxStyle,
  PRESETS,
  presetSheet,
  sizeSummary,
  styleIdOf,
  useWorkSettings,
  type LetteringRules,
  type LetterStyle,
} from "../styles/sheet";
import { Modal, useToast } from "../ui";
import { ImportFontsButton, useFonts } from "./Settings";

type Work = ReturnType<typeof useWorkSettings>;

function fontTitle(fonts: FontsState | null, name: string | null | undefined): string {
  if (!name) return "";
  const f = fonts?.fonts.find((x) => x.name === name);
  if (!f) return name;
  const weight = name.split("-").slice(1).join("-");
  return weight ? `${f.title} ${weight}` : f.title;
}

function cssFamily(fonts: FontsState | null, name: string | null | undefined): string | undefined {
  const f = fonts?.fonts.find((x) => x.name === name);
  return f ? `"${f.family}", "${f.title}"` : undefined;
}

// -- the list -----------------------------------------------------------------------------------

function StyleList({ work, fonts, selected, onSelect, counts, onPresets }: { work: Work; fonts: FontsState | null; selected: string; onSelect: (id: string) => void; counts: Map<string, number> | null; onPresets: () => void }) {
  const t = useT();
  const rules = work.rules;
  const defaultFor = (id: string) =>
    [
      [rules.dialogueStyle, t("默认：对白框", "Default: bubbles")],
      [rules.captionStyle, t("默认：旁白框", "Default: captions")],
      [rules.sfxStyle, t("默认：拟声词", "Default: SFX")],
      [rules.sfxSoftStyle, t("默认：喘息、低语", "Default: soft SFX")],
    ]
      .filter(([s]) => s === id)
      .map(([, label]) => label)
      .join(" · ");
  const add = () => {
    const base = work.sheet.find((s) => s.id === selected) ?? BUILTIN[0];
    let n = 1;
    while (work.sheet.some((s) => s.id === `style-${n}`)) n++;
    const created = { ...base, id: `style-${n}`, name: `${base.name} ${n}` };
    work.saveStyles([...work.sheet, created]).then(() => onSelect(created.id));
  };
  return (
    <aside className="sl">
      <div className="panel-head">
        <div className="row">
          <h3>{t("样式", "Styles")}</h3>
          <span className="muted small">{work.sheet.length}</span>
          <button className="btn small" style={{ marginLeft: "auto" }} onClick={add}>
            {t("＋ 新样式", "+ New")}
          </button>
        </div>
      </div>
      <div className="sl-items">
        {work.sheet.map((s) => {
          const sfx = isSfxStyle(s);
          const font = s.font ?? (s.id === "sfx-soft" ? BUILTIN_FONTS.sfxSoft : sfx ? BUILTIN_FONTS.sfx : BUILTIN_FONTS.dialogue);
          const def = defaultFor(s.id);
          return (
            <div key={s.id} className={s.id === selected ? "sl-item sel" : "sl-item"} onClick={() => onSelect(s.id)}>
              <span className="sl-sample" style={{ fontFamily: cssFamily(fonts, font), color: sfx ? colorOf(s.id) : undefined }}>
                {sfx ? "砰" : "字"}
              </span>
              <div className="sl-text">
                <b>{s.name}</b>
                <span className="muted small ellipsis">
                  {sfx && s.artMode === "auto" ? t("按原字风格（艺术字）", "Art style from the original") : fontTitle(fonts, font)} · {sizeSummary(s)}
                </span>
                {def && <span className="sl-def">{def}</span>}
              </div>
              <span className="muted small">{counts?.get(s.id) ?? ""}</span>
            </div>
          );
        })}
      </div>
      <div className="sl-foot">
        <button className="btn small" onClick={onPresets}>
          {t("套用预设…", "Apply a preset…")}
        </button>
      </div>
    </aside>
  );
}

// -- the editor ---------------------------------------------------------------------------------

function Ctl({ label, set, children, hint, onReset }: { label: string; set?: boolean; children: ReactNode; hint?: string; onReset?: () => void }) {
  return (
    <div className="ctrl">
      <label>{label}</label>
      <div className={set ? "in set" : "in"}>
        {children}
        {set && onReset && (
          <button className="reset" onClick={onReset}>
            ⟲
          </button>
        )}
      </div>
      {hint && <span className="muted small">{hint}</span>}
    </div>
  );
}

/** A number edited as a percentage of the page width (with its pixels on a 1000 px page). */
function Percent({ value, onChange, auto }: { value: number | null; onChange: (v: number | null) => void; auto: string }) {
  const [text, setText] = useState(value == null ? "" : (value * 100).toFixed(1));
  useEffect(() => setText(value == null ? "" : (value * 100).toFixed(1)), [value]);
  return (
    <>
      <input
        type="number"
        step={0.1}
        placeholder={auto}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => {
          const n = parseFloat(text);
          onChange(text.trim() === "" || Number.isNaN(n) ? null : n / 100);
        }}
        onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
      />
      <span className="muted nowrap">%{value != null ? ` ≈ ${Math.round(value * 1000)} px` : ""}</span>
    </>
  );
}

function Num({ value, onChange, auto, step }: { value: number | null; onChange: (v: number | null) => void; auto: string; step: number }) {
  const [text, setText] = useState(value == null ? "" : String(value));
  useEffect(() => setText(value == null ? "" : String(value)), [value]);
  return (
    <input
      type="number"
      step={step}
      placeholder={auto}
      value={text}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => {
        const n = parseFloat(text);
        onChange(text.trim() === "" || Number.isNaN(n) ? null : n);
      }}
      onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
    />
  );
}

export function FontPicker({ fonts, value, onPick, onClose, title }: { fonts: FontsState | null; value: string | null; onPick: (name: string | null) => void; onClose: () => void; title: string }) {
  const t = useT();
  const [query, setQuery] = useState("");
  const list = (fonts?.fonts ?? []).filter((f) => f.chinese && (!query || `${f.title} ${f.name} ${f.family}`.toLowerCase().includes(query.toLowerCase())));
  return (
    <Modal title={title} subtitle={t("只列出这台电脑能写中文的字体（系统自带 + 你导入的），每行用字体本身预览", "Fonts on this computer that can letter Chinese")} onClose={onClose} wide>
      <div className="row">
        <input type="search" className="grow" autoFocus placeholder={t("搜索字体", "Search")} value={query} onChange={(e) => setQuery(e.target.value)} />
        <button className="btn" onClick={() => (onPick(null), onClose())}>
          {t("用程序默认", "Use the default")}
        </button>
      </div>
      <div className="fontlist">
        {list.map((f) => (
          <div key={f.name} className={f.name === value ? "fl on" : "fl"} onClick={() => (onPick(f.name), onClose())}>
            <span style={{ fontFamily: `"${f.family}"`, fontSize: 18 }}>
              {f.title} {f.name.split("-").slice(1).join("-")} · 美度小姐，越舒服的话
            </span>
            <span className="muted small">{f.imported ? t("已导入", "Imported") : t("系统", "System")}</span>
          </div>
        ))}
        {!list.length && <div className="fl muted">{t("没有符合的字体", "No match")}</div>}
      </div>
    </Modal>
  );
}

function Preview({ work, style, anchor }: { work: Work; style: LetterStyle; anchor: string | null }) {
  const t = useT();
  const [chapter, setChapter] = useState<ChapterState | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (anchor) post<ChapterState>("/chapters/state", { path: anchor }).then(setChapter, () => undefined);
  }, [anchor]);
  // A region of this chapter that uses the style, else a translated one of its kind shown with it.
  const sample = useMemo(() => {
    const regions = chapter?.regions.regions.filter((r) => r.translation) ?? [];
    const sfx = isSfxStyle(style);
    return (
      regions.find((r) => styleIdOf(work.defaults, r) === style.id) ??
      regions.find((r) => (sfx ? r.kind === "sfx" : r.kind === "bubble")) ??
      regions[0] ??
      null
    );
  }, [chapter, style, work.defaults]);
  const revision = work.state?.settings.revision ?? 0;
  useEffect(() => {
    if (!chapter || !sample || !anchor) return;
    const layout = chapter.layout;
    const index = sliceAt(layout, (boxOf(sample)[1] + boxOf(sample)[3]) / 2);
    const s = layout.slices[index];
    const [, y0, , y1] = boxOf(sample);
    const r0 = Math.max(0, Math.floor((y0 - 80 - s.offsetY) / s.scale));
    const r1 = Math.min(s.height, Math.ceil((y1 + 80 - s.offsetY) / s.scale));
    const regions = chapter.regions.regions.map((r) => (r.id === sample.id ? { ...r, style: style.id } : r));
    let alive = true;
    renderSlice(anchor, index, { rows: [r0, r1], regions })
      .then((b) => alive && setUrl((old) => (old && URL.revokeObjectURL(old), URL.createObjectURL(b))))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [chapter, sample, style, revision, anchor]);
  return (
    <div className="pv">
      <div className="pv-art">{url ? <img src={url} alt="" /> : <div className="muted small" style={{ padding: 24 }}>{t("没有可以预览的译文", "Nothing translated to preview")}</div>}</div>
      <div className="pv-cap muted small">{t("预览：用这一话里真实的一句译文排出来（改动保存后刷新）", "Preview: a real line of this chapter, lettered with the style")}</div>
    </div>
  );
}

function StyleEditor({ work, style, fonts, anchor, count, onDeleted }: { work: Work; style: LetterStyle; fonts: FontsState | null; anchor: string | null; count: number | undefined; onDeleted: () => void }) {
  const t = useT();
  const [picking, setPicking] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const sfx = isSfxStyle(style);
  const set = (change: Partial<LetterStyle>) => work.saveStyles(work.sheet.map((s) => (s.id === style.id ? { ...s, ...change } : s)));
  const builtinFont = style.id === "sfx-soft" ? BUILTIN_FONTS.sfxSoft : sfx ? BUILTIN_FONTS.sfx : BUILTIN_FONTS.dialogue;
  const font = style.font ?? builtinFont;
  const fontInfo = fonts?.fonts.find((f) => f.name === font);
  const missing = fonts !== null && !fontInfo;
  const inUseAsDefault = Object.values(work.rules).includes(style.id);
  const remove = () => {
    if (inUseAsDefault) return;
    work.saveStyles(work.sheet.filter((s) => s.id !== style.id)).then(onDeleted);
  };
  return (
    <div className="se">
      <div className="se-head">
        <div>
          {renaming ? (
            <input
              type="text"
              autoFocus
              defaultValue={style.name}
              onBlur={(e) => (e.target.value.trim() && set({ name: e.target.value.trim().slice(0, 20) }), setRenaming(false))}
              onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
            />
          ) : (
            <h2>{style.name}</h2>
          )}
          <div className="muted small">{count != null ? t(`全书 ${count} 个框在用`, `${count} boxes in the work`) : t("统计用量中…", "Counting…")}</div>
        </div>
        <div className="row" style={{ marginLeft: "auto" }}>
          <button className="btn small ghost" onClick={() => setRenaming(true)}>
            {t("重命名", "Rename")}
          </button>
          <button className="btn small ghost danger" disabled={inUseAsDefault} title={inUseAsDefault ? t("它是某类框的默认样式，先在「排版规则」里换掉", "It is a default style; change that in the rules first") : undefined} onClick={remove}>
            {t("删除", "Delete")}
          </button>
        </div>
      </div>
      <Preview work={work} style={style} anchor={anchor} />
      {missing && (
        <div className="note warn row">
          <span className="grow">{t(`这台电脑没有字体「${font}」：暂时用默认字体代替显示和导出。程序不下载字体，请获取后导入。`, `Font “${font}” is missing here: the default face stands in. Import it to use it.`)}</span>
          <ImportFontsButton small onDone={() => location.reload()} />
        </div>
      )}
      <div className="se-group">
        <h4>{t("字体", "Font")}</h4>
        {sfx && (
          <div className="seg">
            <button className={style.artMode === "auto" ? "on" : ""} onClick={() => set({ artMode: "auto" })}>
              {t("按原字风格自动选艺术字", "Art style from the original")}
            </button>
            <button className={style.artMode === "fixed" ? "on" : ""} onClick={() => set({ artMode: "fixed" })}>
              {t("全书统一一款", "One face for the work")}
            </button>
          </div>
        )}
        <div className="font-pick">
          <span style={{ fontFamily: cssFamily(fonts, font), fontSize: 18 }}>{fontTitle(fonts, font)}</span>
          <span className="muted small">
            {font} · {style.font ? (fontInfo?.imported ? t("已导入", "imported") : t("系统", "system")) : t("程序默认", "default")}
            {sfx && style.artMode === "auto" ? t("（没有艺术字时用）", " (when no art style fits)") : ""}
          </span>
          <button className="btn small" style={{ marginLeft: "auto" }} onClick={() => setPicking(true)}>
            {t("选择字体…", "Choose…")}
          </button>
        </div>
        {sfx && style.artMode === "auto" && (
          <>
            <div className="muted small">{t("看图（Gemini / 千问）判断原字笔触，从勾选的艺术字里挑：", "Seen from the picture, picked among the ticked art styles:")}</div>
            <div className="arts">
              {(fonts?.arts ?? []).map((a) => {
                const on = !style.arts || style.arts.includes(a.id);
                const toggle = () => {
                  const all = (fonts?.arts ?? []).map((x) => x.id);
                  const current = style.arts ?? all;
                  const next = on ? current.filter((x) => x !== a.id) : [...current, a.id];
                  set({ arts: next.length === all.length ? null : next });
                };
                return (
                  <label key={a.id} className={on ? "art on" : "art"} onClick={toggle}>
                    <b>{a.title}</b>
                    <span className="muted small">{fontTitle(fonts, a.font) || a.font}</span>
                    {!a.installed && <span className="pill warn">{t("缺字体", "Missing")}</span>}
                  </label>
                );
              })}
            </div>
          </>
        )}
        {sfx && (
          <div className="grid3">
            <Ctl label={t("手绘感", "Hand-drawn feel")} set={style.jitter != null} onReset={() => set({ jitter: null })} hint={t("字微微歪斜、大小不一", "Letters slightly turned and scaled")}>
              <Num value={style.jitter} step={0.05} auto={t("自动", "auto")} onChange={(v) => set({ jitter: v })} />
            </Ctl>
          </div>
        )}
      </div>
      <div className="se-group">
        <h4>{t("字号", "Size")}</h4>
        <div className="seg">
          <button className={style.sizeMode === "auto" ? "on" : ""} onClick={() => set({ sizeMode: "auto" })}>
            {sfx ? t("跟随原字", "Like the original") : t("自动（跟随原文）", "Automatic")}
          </button>
          <button className={style.sizeMode === "fixed" ? "on" : ""} onClick={() => set({ sizeMode: "fixed", sizeFixed: style.sizeFixed ?? 0.04 })}>
            {t("固定字号", "Fixed")}
          </button>
        </div>
        <div className="grid3">
          {style.sizeMode === "fixed" ? (
            <Ctl label={t("字号（页宽比例）", "Size (share of width)")} set>
              <Percent value={style.sizeFixed} auto="4.0" onChange={(v) => set({ sizeFixed: v ?? 0.04 })} />
            </Ctl>
          ) : sfx ? null : (
            <>
              <Ctl label={t("上限", "Largest")} set={style.sizeMax != null} onReset={() => set({ sizeMax: null })} hint={t("不会比原文的字更大", "Never above the original")}>
                <Percent value={style.sizeMax} auto={t("自动", "auto")} onChange={(v) => set({ sizeMax: v })} />
              </Ctl>
              <Ctl label={t("下限（可读性）", "Smallest (readable)")} set={style.sizeMin != null} onReset={() => set({ sizeMin: null })} hint={t("字多时宁可多换行", "More lines rather than smaller")}>
                <Percent value={style.sizeMin} auto={t("自动", "auto")} onChange={(v) => set({ sizeMin: v })} />
              </Ctl>
            </>
          )}
        </div>
      </div>
      <div className="se-group">
        <h4>{t("外观", "Look")}</h4>
        <div className="grid3">
          <Ctl label={t("颜色", "Colour")} set={style.color != null} onReset={() => set({ color: null })}>
            <input type="color" value={style.color ?? "#141414"} onChange={(e) => set({ color: e.target.value.toUpperCase() })} />
            <span className="small grow">{style.color ?? (sfx ? t("取原字颜色", "From the original") : t("自动（白底黑字 / 黑底白字）", "Automatic"))}</span>
          </Ctl>
          <Ctl label={t("描边", "Outline")} set={style.strokeColor != null} onReset={() => set({ strokeColor: null })}>
            <select value={style.strokeColor ?? ""} onChange={(e) => set({ strokeColor: e.target.value || null })}>
              <option value="">{t("自动", "Automatic")}</option>
              <option value="none">{t("无", "None")}</option>
              <option value="#FFFFFF">{t("白边", "White")}</option>
              <option value="#141414">{t("黑边", "Black")}</option>
            </select>
          </Ctl>
          <Ctl label={t("描边粗细", "Outline width")} set={style.strokeWidth != null} onReset={() => set({ strokeWidth: null })}>
            <Num value={style.strokeWidth} step={0.01} auto={t("自动", "auto")} onChange={(v) => set({ strokeWidth: v })} />
          </Ctl>
          <Ctl label={t("行距", "Line spacing")} set={style.lineSpacing != null} onReset={() => set({ lineSpacing: null })}>
            <Num value={style.lineSpacing} step={0.05} auto="1.22" onChange={(v) => set({ lineSpacing: v })} />
          </Ctl>
          {!sfx && (
            <Ctl label={t("对齐", "Alignment")} set={style.align != null} onReset={() => set({ align: null })}>
              <select value={style.align ?? ""} onChange={(e) => set({ align: (e.target.value || null) as LetterStyle["align"] })}>
                <option value="">{t("居中（自动）", "Centred")}</option>
                <option value="left">{t("左对齐", "Left")}</option>
                <option value="right">{t("右对齐", "Right")}</option>
              </select>
            </Ctl>
          )}
        </div>
      </div>
      <div className="note">{t("灰色 = 程序自动决定，橙框 = 你为这部作品定的。改了以后，全书用这个样式、且没有单独调过这一项的框都会跟着变。", "Grey: automatic; orange: set for this work. Every box with this style follows, unless adjusted by hand.")}</div>
      {picking && <FontPicker fonts={fonts} value={style.font} title={t(`「${style.name}」的字体`, `Font of “${style.name}”`)} onPick={(name) => set({ font: name })} onClose={() => setPicking(false)} />}
    </div>
  );
}

function PresetDialog({ work, onClose }: { work: Work; onClose: () => void }) {
  const t = useT();
  const toast = useToast();
  const { settings, update } = useApp();
  const fonts = useFonts().state;
  const [tab, setTab] = useState<"builtin" | "mine" | "work">("builtin");
  const mine = settings.stylePresets ?? [];
  const has = (name: string) => !fonts || fonts.fonts.some((f) => f.name === name);
  const apply = async (styles: LetterStyle[], rules?: LetteringRules) => {
    await work.save(rules ? { styles, rules } : { styles });
    toast({ text: t("已套用", "Applied") });
    onClose();
  };
  const fromWork = async () => {
    const { open } = await import("@tauri-apps/plugin-dialog");
    const folder = await open({ directory: true, title: t("选择另一部作品的文件夹", "Choose another work's folder") });
    if (typeof folder !== "string") return;
    try {
      const series = await api.series(folder);
      if (!series.chapters[0]) throw new Error(t("那个文件夹里没有章节", "No chapters there"));
      const other = await post<{ settings: { typesetDefaults: { styles: LetterStyle[]; rules: LetteringRules } } }>("/series/settings", { path: series.chapters[0].path });
      const d = other.settings.typesetDefaults;
      await apply(d.styles.length ? d.styles : BUILTIN, d.rules);
    } catch (e) {
      toast({ text: t("复制失败", "Could not copy"), detail: (e as EngineError).message ?? String(e), error: true });
    }
  };
  const saveMine = () => {
    const name = prompt(t("预设名称", "Preset name"), t("我的预设", "My preset"));
    if (!name) return;
    update({ stylePresets: [...mine, { name, styles: work.sheet, rules: work.rules }] });
  };
  return (
    <Modal
      wide
      title={t("套用预设", "Apply a preset")}
      subtitle={t("替换本作品的整张样式表；框里单独调过的不受影响。", "Replaces the work's style sheet; adjustments made on a box stay.")}
      onClose={onClose}
      footer={
        <>
          <span className="muted small grow">{t("缺字体的预设会标出来，程序不会下载字体", "Presets with missing fonts are marked; fonts are never downloaded")}</span>
          <button className="btn" onClick={saveMine}>
            {t("把当前样式表存为我的预设", "Save the current sheet as a preset")}
          </button>
        </>
      }
    >
      <div className="seg">
        <button className={tab === "builtin" ? "on" : ""} onClick={() => setTab("builtin")}>
          {t("内置", "Built-in")}
        </button>
        <button className={tab === "mine" ? "on" : ""} onClick={() => setTab("mine")}>
          {t(`我的预设 ${mine.length}`, `Mine ${mine.length}`)}
        </button>
        <button className={tab === "work" ? "on" : ""} onClick={() => setTab("work")}>
          {t("从其他作品复制", "From another work")}
        </button>
      </div>
      {tab === "builtin" && (
        <div className="presets">
          <div className="preset" onClick={() => apply(BUILTIN)}>
            <div className="pz">{t("程序默认", "Default")}</div>
            <b>{t("程序默认", "Default")}</b>
            <span className="muted small">{t("回到内置样式表", "Back to the built-in sheet")}</span>
          </div>
          {PRESETS.map((p) => {
            const missing = p.fonts.filter((f) => !has(f));
            return (
              <div key={p.id} className="preset" onClick={() => apply(presetSheet(p.fonts))}>
                <div className="pz">
                  <span style={{ fontFamily: cssFamily(fonts, p.fonts[0]) }}>{t("对白文字", "Dialogue")}</span>
                  <span style={{ fontFamily: cssFamily(fonts, p.fonts[1]), fontWeight: 900, color: "#e8590c", fontSize: 24 }}>砰！</span>
                </div>
                <b>{p.title}</b>
                <span className="muted small">{p.detail}</span>
                {missing.length > 0 && <span className="pill warn">{t(`缺 ${missing.length} 款字体`, `${missing.length} fonts missing`)}</span>}
              </div>
            );
          })}
        </div>
      )}
      {tab === "mine" && (
        <div className="presets">
          {mine.map((p, i) => (
            <div key={i} className="preset" onClick={() => apply(p.styles as LetterStyle[], p.rules as LetteringRules)}>
              <b>{p.name}</b>
              <span className="muted small">{t(`${(p.styles as LetterStyle[]).length} 个样式`, `${(p.styles as LetterStyle[]).length} styles`)}</span>
              <button className="btn small ghost danger" onClick={(e) => (e.stopPropagation(), update({ stylePresets: mine.filter((_, j) => j !== i) }))}>
                {t("删除", "Delete")}
              </button>
            </div>
          ))}
          {!mine.length && <div className="muted">{t("还没有自己的预设：调好一部作品后点下面的按钮保存。", "No presets yet: save one from a work you have set up.")}</div>}
        </div>
      )}
      {tab === "work" && (
        <div className="col">
          <div className="muted">{t("选一部已经调好的作品，把它的样式表和排版规则复制过来。", "Pick a work you have set up to copy its styles and rules.")}</div>
          <button className="btn primary" style={{ alignSelf: "flex-start" }} onClick={fromWork}>
            {t("选择作品文件夹…", "Choose a work…")}
          </button>
        </div>
      )}
    </Modal>
  );
}

/** How many boxes of the whole work use each style (read from every chapter's regions). */
function useCounts(work: Work, chapters: string[]) {
  const [counts, setCounts] = useState<Map<string, number> | null>(null);
  const key = `${work.state?.settings.revision ?? 0}:${chapters.join("|")}`;
  useEffect(() => {
    if (!work.state || !chapters.length) return;
    let alive = true;
    (async () => {
      const m = new Map<string, number>();
      for (const path of chapters) {
        const s = await post<ChapterState>("/chapters/state", { path }).catch(() => null);
        s?.regions.regions.forEach((r: Region) => {
          const id = styleIdOf(work.defaults, r);
          m.set(id, (m.get(id) ?? 0) + 1);
        });
      }
      if (alive) setCounts(m);
    })();
    return () => {
      alive = false;
    };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return counts;
}

export function StylesSection({ work, anchor, chapters, initial }: { work: Work; anchor: string | null; chapters: string[]; initial?: string }) {
  const t = useT();
  const fonts = useFonts().state;
  const [selected, setSelected] = useState(initial ?? "dialogue");
  const [presets, setPresets] = useState(false);
  const counts = useCounts(work, chapters);
  const style = work.sheet.find((s) => s.id === selected) ?? work.sheet[0];
  if (!work.state) return <div className="muted">{t("读取中…", "Loading…")}</div>;
  return (
    <div className="styles-split">
      <StyleList work={work} fonts={fonts} selected={style.id} onSelect={setSelected} counts={counts} onPresets={() => setPresets(true)} />
      <StyleEditor key={style.id} work={work} style={style} fonts={fonts} anchor={anchor} count={counts?.get(style.id) ?? (counts ? 0 : undefined)} onDeleted={() => setSelected(work.sheet[0].id)} />
      {presets && <PresetDialog work={work} onClose={() => setPresets(false)} />}
      {work.error && <div className="toast error">{work.error}</div>}
    </div>
  );
}

// -- rules --------------------------------------------------------------------------------------

function Seg<V extends string>({ value, options, onChange }: { value: V; options: [V, string][]; onChange: (v: V) => void }) {
  return (
    <div className="seg">
      {options.map(([v, label]) => (
        <button key={v} className={v === value ? "on" : ""} onClick={() => onChange(v)}>
          {label}
        </button>
      ))}
    </div>
  );
}

export function RulesSection({ work }: { work: Work }) {
  const t = useT();
  const r = work.rules;
  const set = (change: Partial<LetteringRules>) => work.saveRules({ ...r, ...change });
  const styleSelect = (key: keyof LetteringRules, onlySfx: boolean) => (
    <select value={r[key]} onChange={(e) => set({ [key]: e.target.value })} style={{ minWidth: 150 }}>
      {work.sheet
        .filter((s) => isSfxStyle(s) === onlySfx)
        .map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
    </select>
  );
  const row = (title: string, hint: string, control: ReactNode) => (
    <div className="gr">
      <div className="t">
        <div>{title}</div>
        {hint && <div className="muted small">{hint}</div>}
      </div>
      {control}
    </div>
  );
  if (!work.state) return <div className="muted">{t("读取中…", "Loading…")}</div>;
  return (
    <section>
      <h2>{t("排版规则（本作品）", "Lettering rules (this work)")}</h2>
      <div className="muted small">{t("对所有样式都生效的写法规范；预览和导出都按这里统一。", "Writing rules for every style, in previews and exports.")}</div>
      <h3 style={{ marginTop: 18 }}>{t("标点", "Punctuation")}</h3>
      <div className="group">
        {row(t("省略号", "Ellipsis"), t("… / ... / 。。。 统一写成", "…, ..., 。。。 all become"), <Seg value={r.ellipsis} options={[["auto", t("自动", "Auto")], ["……", "……"], ["…", "…"], ["···", "···"]]} onChange={(v) => set({ ellipsis: v })} />)}
        {row(t("问号、叹号连用", "?! runs"), t("例：真的吗？！", "e.g. 真的吗？！"), <Seg value={r.marks} options={[["half", t("半角 ?!", "Half-width ?!")], ["full", t("全角 ？！", "Full-width ？！")], ["keep", t("保持原样", "As typed")]]} onChange={(v) => set({ marks: v })} />)}
        {row(t("引号", "Quotes"), "", <Seg value={r.quotes} options={[["keep", t("保持原样", "As typed")], ["corner", "「」『』"], ["curly", "“”‘’"]]} onChange={(v) => set({ quotes: v })} />)}
        {row(t("波浪号", "Tilde"), t("辛苦了～", "辛苦了～"), <Seg value={r.tilde} options={[["keep", t("保持原样", "As typed")], ["full", "～"], ["half", "~"]]} onChange={(v) => set({ tilde: v })} />)}
        {row(t("句末句号", "Final full stop"), t("漫画气泡里通常不写句号", "Bubbles usually go without one"), <Seg value={r.period} options={[["keep", t("保留", "Keep")], ["drop", t("去掉", "Drop")]]} onChange={(v) => set({ period: v })} />)}
      </div>
      <h3>{t("排版方向", "Writing")}</h3>
      <div className="group">
        {row(
          t("对白和旁白", "Dialogue and captions"),
          t("自动：气泡或框明显高于宽时竖排（日漫常见），其余横排。单个框可在「排字」里另设。", "Auto: down in boxes clearly taller than wide (manga), else across. Any box can be set on its own."),
          <Seg
            value={work.defaults?.writing ?? "language"}
            options={[
              ["language", work.state.settings.sourceLanguage === "ja" ? t("按语言（自动）", "By language (auto)") : t("按语言（横排）", "By language (across)")],
              ["auto", t("自动", "Auto")],
              ["horizontal", t("全部横排", "All across")],
              ["vertical", t("全部竖排", "All down")],
            ]}
            onChange={(v) => work.save({ writing: v === "language" ? null : v })}
          />,
        )}
      </div>
      <h3>{t("新框默认用哪个样式", "Default style of new boxes")}</h3>
      <div className="group">
        {row(t("对白框", "Bubbles"), "", styleSelect("dialogueStyle", false))}
        {row(t("旁白框（框外文字）", "Captions"), "", styleSelect("captionStyle", false))}
        {row(t("拟声词", "SFX"), t("看起来是喘息、低语的用轻声样式", "Soft sounds use the soft style"), <div className="row">{styleSelect("sfxStyle", true)}<span className="muted small">{t("轻声", "Soft")}</span>{styleSelect("sfxSoftStyle", true)}</div>)}
      </div>
      <div className="muted small">{t("断行规则（按词断行、避头尾、语气词不单独成行、人名术语不拆开）始终生效；手动固定的断行不受影响。", "Line breaking (by words, kinsoku, no lone particles, names kept whole) always applies; lines fixed by hand are kept.")}</div>
    </section>
  );
}
