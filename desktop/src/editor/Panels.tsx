// The editor's side panels: the region list (left) and the inspector (right).
import { erasingName, PROVIDERS, seeingName, useAiServices, type Provider } from "../ai";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { keys, post } from "../api";
import type { JobStatus } from "../contract/job_status";
import { useT, type T } from "../i18n";
import { useSfxDictionary } from "../pages/SfxDictionary";
import { useApp } from "../state";
import { FontPicker } from "../pages/StyleSheet";
import { useFonts } from "../pages/Settings";
import { BUILTIN_FONTS, colorOf, sizeSummary, styleIdOf, type LetterStyle, useWorkSettings } from "../styles/sheet";
import { Icon, useToast } from "../ui";
import type { LiveEdit } from "./Canvas";
import type { LetteringBox, LetteringState } from "../contract/lettering_state";
import { boxOf, sliceAt, STOPPED, type ChapterApi, type Op, type Region, type Style } from "./chapter";

export function kindName(kind: Region["kind"], t: T): string {
  return { bubble: t("对白", "Dialogue"), text: t("旁白", "Caption"), sfx: t("拟声词", "SFX") }[kind];
}

/** Why OCR suggested a region may be a sound effect. */
export function hintReason(r: Region, t: T): string {
  // Older suggestions carry no reason: a bubble was suggested only when nothing was read.
  if (r.sfxHintReason === "unread" || (!r.sfxHintReason && r.kind === "bubble")) return t("对白框里没识别出文字", "Nothing could be read in this bubble");
  const n = [...(r.sourceText ?? "")].filter((c) => c >= "\uac00" && c <= "\ud7a3").length;
  return t(`框外文字，只识别出 ${n} 个字（≤4 个字的多半是拟声词）`, `Free text with only ${n} syllables read`);
}

/** Why a region wants a person's look, if it does (tone, label, details). */
export function attention(r: Region, reviewing: boolean, t: T): [string, string, string?] | null {
  if (reviewing) return r.review !== "confirmed" ? ["amber", t("待确认", "To confirm")] : ["ok", t("已确认", "Confirmed")];
  if (r.sfxHint) return ["amber", t("疑似拟声", "Maybe SFX"), hintReason(r, t)];
  // Only a guessed translation waits for a person (the confirm button is on the right); one not
  // translated yet is just that, like dialogue before the draft.
  if (r.kind === "sfx" && r.sfxGuessed && r.translation) return ["amber", t("待确认", "To confirm")];
  if (r.polishNote) return ["warn", t("有提示", "Note")];
  if (r.translationEdited) return ["", t("手改", "Edited")];
  if (r.polishChange) return ["info", t("润色", "Polished")];
  return null;
}

type Filter = "all" | "attention" | "sfx" | "notes" | "styled";

export function RegionList({
  regions,
  numbers,
  selected,
  onSelect,
  reviewing,
  collapsed,
  onCollapse,
  onAdd,
  onSettleHints,
}: {
  regions: Region[];
  numbers: Map<string, number>;
  selected: string | null;
  onSelect: (id: string) => void;
  reviewing: boolean;
  collapsed: boolean;
  onCollapse: (c: boolean) => void;
  onAdd?: () => void;
  /** Decide every suggested SFX at once (true: they are SFX). */
  onSettleHints?: (sfx: boolean) => void;
}) {
  const t = useT();
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const list = useRef<HTMLDivElement>(null);
  const counts = useMemo(
    () => ({
      all: regions.length,
      attention: regions.filter((r) => attention(r, reviewing, t)?.[0] === "amber").length,
      sfx: regions.filter((r) => r.kind === "sfx").length,
      notes: regions.filter((r) => r.polishNote).length,
      styled: regions.filter((r) => r.typeset).length,
    }),
    [regions, reviewing, t],
  );
  const shown = regions.filter((r) => {
    if (filter === "attention" && attention(r, reviewing, t)?.[0] !== "amber") return false;
    if (filter === "sfx" && r.kind !== "sfx") return false;
    if (filter === "notes" && !r.polishNote) return false;
    if (filter === "styled" && !r.typeset) return false;
    if (query) {
      const q = query.toLowerCase();
      return [r.sourceText, r.translation, r.draftText].some((s) => s?.toLowerCase().includes(q));
    }
    return true;
  });
  useEffect(() => {
    list.current?.querySelector(".reg.sel")?.scrollIntoView({ block: "nearest" });
  }, [selected]);

  if (collapsed)
    return (
      <aside className="left collapsed" onClick={() => onCollapse(false)} title={t("展开区域列表", "Show the region list")}>
        <Icon name="chevronRight" size={14} />
        <span className="vertical">
          {t("区域列表", "Regions")} {regions.length}
        </span>
      </aside>
    );

  const filters: [Filter, string][] = [
    ["all", t("全部", "All")],
    ["attention", t("待确认", "To check")],
    ["sfx", t("拟声词", "SFX")],
    ...(reviewing
      ? []
      : ([
          ["notes", t("有提示", "Notes")],
          ["styled", t("手动排字", "Styled")],
        ] as [Filter, string][])),
  ];
  return (
    <aside className="left">
      <div className="panel-head">
        <div className="row">
          <button className="btn ghost icon small" title={t("收起", "Collapse")} onClick={() => onCollapse(true)}>
            <Icon name="chevronLeft" size={14} />
          </button>
          <h3>{t("区域", "Regions")}</h3>
          <span className="muted small">{regions.length}</span>
          <span className="grow" />
          {onAdd && (
            <button className="btn small" onClick={onAdd}>
              <Icon name="plus" /> {t("画框", "Box")} <span className="kbd">B</span>
            </button>
          )}
        </div>
        <input type="search" placeholder={t("搜索原文或译文", "Search source or translation")} value={query} onChange={(e) => setQuery(e.target.value)} />
        <div className="filters">
          {filters.map(([f, label]) => (
            <button key={f} className={f === filter ? "on" : ""} onClick={() => setFilter(f)}>
              {label} {counts[f]}
            </button>
          ))}
        </div>
      </div>
      {filter === "attention" && !reviewing && onSettleHints && regions.some((r) => r.sfxHint) && (
        <div className="bulk">
          <span className="muted small">{t(`${regions.filter((r) => r.sfxHint).length} 个疑似拟声词：`, `${regions.filter((r) => r.sfxHint).length} suggested SFX:`)}</span>
          <button className="btn small" onClick={() => onSettleHints(true)}>
            {t("全部是", "All are")}
          </button>
          <button className="btn small ghost" onClick={() => onSettleHints(false)}>
            {t("全部不是", "None are")}
          </button>
        </div>
      )}
      <div className="regions" ref={list}>
        {shown.map((r) => {
          const tag = attention(r, reviewing, t);
          return (
            <div key={r.id} className={r.id === selected ? "reg sel" : "reg"} onClick={() => onSelect(r.id)}>
              <span className="no">{numbers.get(r.id)}</span>
              <div className="src ellipsis">
                <i className={`kind k-${r.kind}`} />
                {reviewing ? kindName(r.kind, t) : r.sourceText?.replace(/\n/g, " ") || <span className="muted">{kindName(r.kind, t)}</span>}
              </div>
              <span className="tag">{tag && <span className={`pill ${tag[0]}`} title={tag[2]}>{tag[1]}</span>}</span>
              <div className="tr ellipsis">
                {reviewing ? <span className="muted">{r.sourceText?.replace(/\n/g, " ") ?? (r.origin === "manual" ? t("手动画的框", "Drawn by hand") : `${t("置信", "score")} ${r.score?.toFixed(2) ?? "—"}`)}</span> : r.translation?.replace(/\n/g, " ") || <span className="muted">—</span>}
              </div>
            </div>
          );
        })}
        {!shown.length && <div className="muted small" style={{ padding: 16 }}>{t("没有符合的区域", "No matching regions")}</div>}
      </div>
    </aside>
  );
}

// -- inspector ------------------------------------------------------------------------------------

/** A text field saved when it loses focus (or on ⌘↩). */
function TextField({
  value,
  onSave,
  main,
  placeholder,
  rows,
  onLive,
}: {
  value: string;
  onSave: (v: string) => void;
  main?: boolean;
  placeholder?: string;
  rows?: number;
  /** Called as the text changes (null: the edit was cancelled). */
  onLive?: (text: string | null) => void;
}) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const save = () => text !== value && onSave(text);
  return (
    <textarea
      className={main ? "ta main" : "ta"}
      rows={rows ?? Math.min(6, Math.max(2, text.split("\n").length))}
      value={text}
      placeholder={placeholder}
      onChange={(e) => {
        setText(e.target.value);
        onLive?.(e.target.value);
      }}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          save();
          (e.target as HTMLTextAreaElement).blur();
        }
        if (e.key === "Escape") {
          setText(value);
          onLive?.(null);
          (e.target as HTMLTextAreaElement).blur();
        }
        e.stopPropagation();
      }}
    />
  );
}

function Field({ label, right, children }: { label: ReactNode; right?: ReactNode; children: ReactNode }) {
  return (
    <div className="field">
      <div className="lab">
        {label}
        <span className="r">{right}</span>
      </div>
      {children}
    </div>
  );
}

/** The kind of a region, each in its box colour on the page; the chosen one is filled. */
export function KindPicker({ kind, onPick }: { kind: Region["kind"]; onPick: (k: Region["kind"]) => void }) {
  const t = useT();
  return (
    <div className="kindpick">
      {(["bubble", "text", "sfx"] as const).map((k, i) => (
        <button key={k} className={`k-${k} ${kind === k ? "on" : ""}`} onClick={() => onPick(k)}>
          {kind === k && <Icon name="check" size={14} />}
          {kindName(k, t)}
          <span className="kbd">{i + 1}</span>
        </button>
      ))}
    </div>
  );
}

/** Print or drawn, picked like the kind (same buttons). */
function GlyphPicker({ glyphs, onPick }: { glyphs: "print" | "drawn"; onPick: (g: "print" | "drawn") => void }) {
  const t = useT();
  return (
    <div className="kindpick two">
      {(["print", "drawn"] as const).map((g) => (
        <button key={g} className={`k-glyph ${glyphs === g ? "on" : ""}`} onClick={() => g !== glyphs && onPick(g)}>
          {glyphs === g && <Icon name="check" size={14} />}
          {g === "print" ? t("印刷体", "Print") : t("变形字", "Drawn")}
        </button>
      ))}
    </div>
  );
}

export function ReviewInspector({ r, number, chapter }: { r: Region | null; number?: number; chapter: ChapterApi }) {
  const t = useT();
  const pending = chapter.regions.filter((x) => x.review !== "confirmed").length;
  return (
    <aside className="right">
      <div className="tabs">
        <button className="on">{t("审查", "Review")}</button>
      </div>
      <div className="insp">
        {r ? (
          <>
            <div className="insp-head">
              <b>#{number}</b>
              {r.review === "confirmed" ? <span className="pill ok">{t("已确认", "Confirmed")}</span> : <span className="pill amber">{t("待确认", "To confirm")}</span>}
            </div>
            {/* Two separate things: the kind gives the style, the glyphs say how 识别 reads it. */}
            <Field label={t("类型", "Kind")} right={t("决定排字样式", "gives the style")}>
              <KindPicker kind={r.kind} onPick={(k) => chapter.send([{ op: "update", id: r.id, kind: k }])} />
            </Field>
            <Field label={t("字形", "Glyphs")} right={r.glyphsEdited ? t("手动", "set by hand") : t("默认：拟声词按变形字", "default: SFX are drawn")}>
              <GlyphPicker glyphs={r.glyphs ?? (r.kind === "sfx" ? "drawn" : "print")} onPick={(g) => chapter.send([{ op: "update", id: r.id, glyphs: g }])} />
              <div className="muted small">{t("决定识别时用哪个模型：印刷体用文字识别，变形字（手写、美术字）用变形字模型", "Decides how 识别 reads it: print by the text OCR, drawn by the handwriting model")}</div>
            </Field>
            <div className="kv">
              <span>{t("来源", "Origin")}</span>
              <span>{r.origin === "manual" ? t("手动画的框", "Drawn by hand") : t("自动检测", "Detected")}</span>
              <span>{t("检测置信", "Score")}</span>
              <span>{r.score?.toFixed(2) ?? "—"}</span>
              <span>{t("选框组成", "Outline")}</span>
              <span>
                {r.bubbleBox && r.textBox
                  ? t("气泡外框 + 文字区（虚线）", "bubble + text area (dashed)")
                  : r.bubbleBox
                    ? t("只有气泡外框（文字区没检测到）", "bubble only (no text area found)")
                    : t("只有文字区", "text area only")}
              </span>
            </div>
            <div className="note">{t("审查只看框：位置、类型、字形对不对，漏掉的字补画框，误检的删掉。文字内容在「识别」之后再改。", "Review checks the boxes: their place, kind and glyphs. Draw what was missed, delete false ones. Text comes after OCR.")}</div>
            <div className="row">
              <button
                className={r.review === "confirmed" ? "btn small confirmed" : "btn small"}
                title={r.review === "confirmed" ? t("再点一下取消确认", "Click again to undo") : undefined}
                onClick={() => chapter.send([{ op: "update", id: r.id, review: r.review === "confirmed" ? "pending" : "confirmed" }])}
              >
                <Icon name="check" /> {r.review === "confirmed" ? t("已确认", "Confirmed") : t("确认", "Confirm")} <span className="kbd">⏎</span>
              </button>
              <button className="btn small danger" onClick={() => chapter.send([{ op: "delete", id: r.id }])}>
                {t("删除", "Delete")} <span className="kbd">⌫</span>
              </button>
            </div>
          </>
        ) : (
          <div className="muted">{t("在左边列表或图上点一个框。", "Pick a box in the list or on the page.")}</div>
        )}
      </div>
      <div className="insp-foot">
        <span className="muted small">{t(`还有 ${pending} 个待确认`, `${pending} to confirm`)}</span>
        <button className="btn small primary" onClick={() => chapter.runStep("review")}>
          {t("完成审查", "Finish review")}
        </button>
      </div>
    </aside>
  );
}

type Tab = "text" | "type" | "clean";

function NumberCtl({ label, value, auto, unit, step, onChange }: { label: string; value: number | null | undefined; auto: string; unit?: string; step?: number; onChange: (v: number | null) => void }) {
  const [text, setText] = useState(value == null ? "" : String(Math.round(value * 100) / 100));
  useEffect(() => setText(value == null ? "" : String(Math.round(value * 100) / 100)), [value]);
  const set = value != null;
  return (
    <div className="ctrl">
      <label>{label}</label>
      <div className={set ? "in set" : "in"}>
        <input
          type="number"
          step={step ?? 1}
          placeholder={auto}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onBlur={() => {
            const n = parseFloat(text);
            if (text.trim() === "") value != null && onChange(null);
            else if (!Number.isNaN(n) && n !== value) onChange(n);
          }}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === "Enter") (e.target as HTMLInputElement).blur();
          }}
        />
        {unit && <span className="muted">{unit}</span>}
        {set && (
          <button className="reset" title="⟲" onClick={() => onChange(null)}>
            ⟲
          </button>
        )}
      </div>
    </div>
  );
}

function ColorCtl({
  label,
  value,
  onChange,
  allowNone,
  drawn,
}: {
  label: string;
  value: string | null | undefined;
  onChange: (v: string | null) => void;
  allowNone?: boolean;
  /** What is drawn now ("none": no outline), shown while the value is automatic. */
  drawn?: string | null;
}) {
  const t = useT();
  const set = value != null;
  const effective = set ? value : drawn;
  const swatch = effective && effective !== "none" ? effective : "#141414";
  return (
    <div className="ctrl">
      <label>{label}</label>
      <div className={set ? "in set" : "in"}>
        <input type="color" className={effective === "none" ? "none" : ""} value={swatch} onChange={(e) => onChange(e.target.value.toUpperCase())} />
        <span className="grow small nowrap">
          {set
            ? value === "none"
              ? t("无", "None")
              : value
            : drawn === undefined
              ? t("自动", "Auto")
              : drawn === "none"
                ? t("自动 · 无", "Auto · none")
                : t(`自动 · ${drawn}`, `Auto · ${drawn}`)}
        </span>
        {allowNone && value !== "none" && (
          <button className="reset" onClick={() => onChange("none")}>
            {t("无", "None")}
          </button>
        )}
        {set && (
          <button className="reset" onClick={() => onChange(null)}>
            ⟲
          </button>
        )}
      </div>
    </div>
  );
}

type Work = ReturnType<typeof useWorkSettings>;

/** The region's style, and moving its own adjustments into a style (new or its own). */
function StyleField({ r, chapter, work, width }: { r: Region; chapter: ChapterApi; work: Work; width: number }) {
  const t = useT();
  const toast = useToast();
  const { go } = useApp();
  const [confirm, setConfirm] = useState(false);
  const current = styleIdOf(work.defaults, r);
  const st = work.sheet.find((s) => s.id === current);
  const own: Style = r.typeset ?? {};
  // The adjustments a style can hold (position, turn, wrap width and fixed lines stay on the box).
  const transferable = (["font", "size", "color", "strokeColor", "strokeWidth", "lineSpacing", "jitter"] as const).filter((k) => own[k] != null);
  const asStyle = (base: LetterStyle): LetterStyle => ({
    ...base,
    ...(own.font != null ? { font: own.font } : {}),
    ...(own.size != null ? { sizeMode: "fixed" as const, sizeFixed: Math.round((own.size / width) * 10000) / 10000 } : {}),
    ...(own.color != null ? { color: own.color } : {}),
    ...(own.strokeColor != null ? { strokeColor: own.strokeColor } : {}),
    ...(own.strokeWidth != null ? { strokeWidth: own.strokeWidth } : {}),
    ...(own.lineSpacing != null ? { lineSpacing: own.lineSpacing } : {}),
    ...(own.jitter != null ? { jitter: own.jitter } : {}),
  });
  const remaining = () => {
    const rest: Record<string, unknown> = { ...own };
    transferable.forEach((k) => delete rest[k]);
    return Object.values(rest).some((v) => v != null) ? rest : null;
  };
  const moveToStyle = async (styles: LetterStyle[], id: string) => {
    await work.saveStyles(styles);
    const rest = remaining();
    chapter.send([{ op: "update", id: r.id, style: id, ...(rest ? { typeset: rest as Style } : { clearTypeset: true }) }]);
  };
  const saveAsNew = () => {
    const name = prompt(t("新样式的名称", "Name of the new style"), `${st?.name ?? ""} 2`);
    if (!name || !st) return;
    let n = 1;
    while (work.sheet.some((s) => s.id === `style-${n}`)) n++;
    const created = { ...asStyle(st), id: `style-${n}`, name: name.slice(0, 20) };
    moveToStyle([...work.sheet, created], created.id).then(() => toast({ text: t(`已存为样式「${created.name}」`, `Saved as “${created.name}”`) }));
  };
  const writeBack = () => {
    if (!st) return;
    moveToStyle(work.sheet.map((s) => (s.id === st.id ? asStyle(s) : s)), st.id).then(() => toast({ text: t(`已写回「${st.name}」`, `“${st.name}” updated`) }));
    setConfirm(false);
  };
  const sameStyle = chapter.regions.filter((x) => styleIdOf(work.defaults, x) === current).length;
  return (
    <div className="field">
      <div className="lab">
        {t("样式", "Style")}
        <span className="r">{t("改样式会影响全书", "A style is shared by the work")}</span>
      </div>
      <div className="style-pick">
        <span className="dot" style={{ background: colorOf(current) }} />
        <select
          value={current}
          onChange={(e) => {
            const id = e.target.value;
            const kindDefault = styleIdOf(work.defaults, { ...r, style: null });
            chapter.send([id === kindDefault ? { op: "update", id: r.id, clearStyle: true } : { op: "update", id: r.id, style: id }]);
          }}
        >
          {work.sheet.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
        <span className="muted small nowrap">{st ? sizeSummary(st) : ""}</span>
      </div>
      <div className="row small wrap">
        <a onClick={() => go({ page: "glossary", section: "styles", style: current })}>{t(`编辑「${st?.name ?? current}」样式`, `Edit “${st?.name ?? current}”`)}</a>
        {transferable.length > 0 && (
          <>
            <span className="muted">·</span>
            <a onClick={saveAsNew}>{t("把这个框的调整存为新样式", "Save this box's adjustments as a new style")}</a>
            <span className="muted">·</span>
            <a onClick={() => setConfirm(true)}>{t("写回样式…", "Write into the style…")}</a>
          </>
        )}
      </div>
      {confirm && st && (
        <div className="note amber col">
          <span>
            {t(
              `把这个框的 ${transferable.length} 项调整写进「${st.name}」：本话 ${sameStyle} 个框（以及全书其它话里用这个样式的框）会一起变。`,
              `Write ${transferable.length} adjustments into “${st.name}”: ${sameStyle} boxes in this chapter (and the rest of the work) follow.`,
            )}
          </span>
          <div className="row">
            <button className="btn small primary" onClick={writeBack}>
              {t("写回", "Write")}
            </button>
            <button className="btn small" onClick={() => setConfirm(false)}>
              {t("取消", "Cancel")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** The face of one region: its own, else its style's; SFX also pick an art style (face + feel). */
function FontField({
  r,
  style,
  work,
  setField,
  setFields,
  drawnFont,
}: {
  r: Region;
  style: Style;
  work: Work;
  drawnFont?: string;
  setField: (key: keyof Style, value: unknown) => void;
  setFields: (fields: Partial<Style>) => void;
}) {
  const t = useT();
  const fonts = useFonts().state;
  const [picking, setPicking] = useState(false);
  const st = work.sheet.find((s) => s.id === styleIdOf(work.defaults, r));
  const sfx = r.kind === "sfx";
  const own = style.font ?? null;
  const shown = own ?? drawnFont ?? st?.font ?? (sfx ? (r.sfxStyle ? fonts?.arts.find((a) => a.id === r.sfxStyle)?.font : null) ?? BUILTIN_FONTS.sfx : BUILTIN_FONTS.dialogue);
  const info = fonts?.fonts.find((f) => f.name === shown);
  const title = info ? `${info.title} ${shown!.split("-").slice(1).join("-")}`.trim() : shown;
  const art = sfx ? fonts?.arts.find((a) => a.font === own) : undefined;
  return (
    <>
      <div className="ctrl">
        <label>{t("字体", "Font")}</label>
        <div className={own ? "in set" : "in"} style={{ cursor: "pointer" }} onClick={() => setPicking(true)}>
          <span className="grow ellipsis" style={{ fontFamily: info ? `"${info.family}"` : undefined, fontSize: 14 }}>
            {title}
          </span>
          {!own && <span className="muted small nowrap">{sfx && !st?.font ? t("自动", "auto") : t("样式", "style")}</span>}
          {own && fonts && !info && <span className="pill warn">{t("缺字体", "Missing")}</span>}
          {own && (
            <button className="reset" title={t("恢复为样式的字体", "Back to the style's font")} onClick={(e) => (e.stopPropagation(), setFields({ font: null, jitter: null }))}>
              ⟲
            </button>
          )}
        </div>
      </div>
      {sfx && (
        <div className="ctrl">
          <label>{t("艺术字", "Art style")}</label>
          <div className={art ? "in set" : "in"}>
            <select
              value={art?.id ?? ""}
              onChange={(e) => {
                const a = fonts?.arts.find((x) => x.id === e.target.value);
                setFields(a ? { font: a.font, jitter: null } : { font: null, jitter: null });
              }}
            >
              <option value="">{t("自动（按原字风格）", "Automatic (from the original)")}</option>
              {(fonts?.arts ?? []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.title}
                  {a.installed ? "" : t("（缺字体）", " (font missing)")}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}
      {picking && <FontPicker fonts={fonts} value={own} title={t("这个框的字体", "Font of this box")} onPick={(name) => setField("font", name)} onClose={() => setPicking(false)} />}
    </>
  );
}

/** How a region is lettered right now (the engine's answer), to show the automatic values. */
function useDrawn(chapter: ChapterApi, r: Region, work: Work): LetteringBox | null {
  const [drawn, setDrawn] = useState<LetteringBox | null>(null);
  const layout = chapter.layout;
  const key = `${chapter.doc?.revision ?? 0}:${work.state?.settings.revision ?? 0}:${r.id}`;
  useEffect(() => {
    if (!layout) return;
    const [, y0, , y1] = boxOf(r);
    let alive = true;
    post<LetteringState>("/chapters/lettering", { path: chapter.path, index: sliceAt(layout, (y0 + y1) / 2) })
      .then((s) => alive && setDrawn(s.items.find((i) => i.id === r.id) ?? null))
      .catch(() => alive && setDrawn(null));
    return () => {
      alive = false;
    };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return drawn;
}

/** 横排 or 竖排 for a dialogue or caption (an SFX: its arrangement); blank: the work's choice. */
function DirectionField({ r, style, drawn, setField }: { r: Region; style: Style; drawn: LetteringBox | null | undefined; setField: (key: keyof Style, value: unknown) => void }) {
  const t = useT();
  const sfx = r.kind === "sfx";
  const options: [Style["direction"] | null, string][] = sfx
    ? [[null, t("自动", "Auto")], ["horizontal", t("横", "Across")], ["vertical", t("竖", "Down")], ["rotated", t("斜", "Slanted")]]
    : [[null, drawn ? (drawn.vertical ? t("自动（竖）", "Auto (down)") : t("自动（横）", "Auto (across)")) : t("自动", "Auto")], ["horizontal", t("横排", "Across")], ["vertical", t("竖排", "Down")]];
  return (
    <Field label={t("排版方向", "Writing")}>
      <div className={style.direction ? "seg set" : "seg"}>
        {options.map(([v, label]) => (
          <button key={v ?? "auto"} className={(style.direction ?? null) === v ? "on" : ""} onClick={() => setField("direction", v)}>
            {label}
          </button>
        ))}
      </div>
    </Field>
  );
}

function TypeTab({ r, number, chapter, work }: { r: Region; number?: number; chapter: ChapterApi; work: Work }) {
  const t = useT();
  const style: Style = r.typeset ?? {};
  const drawn = useDrawn(chapter, r, work);
  const setField = (key: keyof Style, value: unknown) => {
    const next: Record<string, unknown> = { ...style, [key]: value };
    if (value === null || value === undefined) delete next[key];
    const empty = Object.values(next).every((v) => v === null || v === undefined);
    chapter.send([empty ? { op: "update", id: r.id, clearTypeset: true } : { op: "update", id: r.id, typeset: next as Style }]);
  };
  return (
    <>
      <div className="insp-head">
        <b>#{number}</b>
        <span className="muted small grow" style={{ textAlign: "right" }}>
          {t("空白 = 来自样式 · 橙框 = 只改了这个框", "Blank = from the style · orange = this box only")}
        </span>
      </div>
      <StyleField r={r} chapter={chapter} work={work} width={chapter.layout?.width ?? 1000} />
      <FontField r={r} style={style} work={work} drawnFont={drawn?.font} setField={setField} setFields={(fields) => {
        const next: Record<string, unknown> = { ...style, ...fields };
        for (const k of Object.keys(next)) if (next[k] === null || next[k] === undefined) delete next[k];
        chapter.send([Object.keys(next).length ? { op: "update", id: r.id, typeset: next as Style } : { op: "update", id: r.id, clearTypeset: true }]);
      }} />
      <DirectionField r={r} style={style} drawn={drawn} setField={setField} />
      <div className="grid2">
        <NumberCtl label={t("字号", "Size")} value={style.size} auto={drawn ? `${Math.round(drawn.fontSize)}` : t("自动", "auto")} unit="px" onChange={(v) => setField("size", v)} />
        <NumberCtl label={drawn?.vertical ? t("列长", "Column length") : t("宽度", "Width")} value={style.width} auto={drawn ? `${Math.round(drawn.vertical ? drawn.height : drawn.width)}` : t("自动", "auto")} unit="px" onChange={(v) => setField("width", v)} />
        <NumberCtl label={t("行距", "Line spacing")} value={style.lineSpacing} auto={drawn ? drawn.lineSpacing.toFixed(2) : "1.2"} step={0.05} onChange={(v) => setField("lineSpacing", v)} />
        <NumberCtl label={t("旋转", "Rotation")} value={style.rotation} auto={drawn ? `${Math.round(drawn.rotation)}` : "0"} unit="°" onChange={(v) => setField("rotation", v)} />
        <NumberCtl label={t("左右移动", "Move x")} value={style.offsetX} auto="0" unit="px" onChange={(v) => setField("offsetX", v)} />
        <NumberCtl label={t("上下移动", "Move y")} value={style.offsetY} auto="0" unit="px" onChange={(v) => setField("offsetY", v)} />
        <ColorCtl label={t("颜色", "Colour")} value={style.color} drawn={drawn?.color} onChange={(v) => setField("color", v)} />
        <NumberCtl label={t("不透明度", "Opacity")} value={style.opacity} auto={drawn ? `${drawn.opacity}` : "1"} step={0.05} onChange={(v) => setField("opacity", v)} />
        <ColorCtl label={t("描边", "Outline")} value={style.strokeColor} allowNone drawn={drawn ? (drawn.strokeColor ?? "none") : undefined} onChange={(v) => setField("strokeColor", v)} />
        <NumberCtl label={t("描边粗细", "Outline width")} value={style.strokeWidth} auto={drawn ? (drawn.strokeColor ? `${drawn.strokeWidth}` : "0") : t("自动", "auto")} step={0.01} onChange={(v) => setField("strokeWidth", v)} />
      </div>
      {style.lines && (
        <Field label={t("固定的断行", "Fixed line breaks")} right={<a onClick={() => setField("lines", null)}>{t("取消固定", "Unfix")}</a>}>
          <div className="ta">{style.lines.join(" / ")}</div>
        </Field>
      )}
      <div className="row">
        <button className="btn small" disabled={!r.typeset} onClick={() => chapter.send([{ op: "update", id: r.id, clearTypeset: true }])}>
          {t("恢复为样式", "Back to the style")}
        </button>
      </div>
      <div className="note">{keys(t("在译图上拖文字移动，拖侧边改宽度、拖角改字号、拖顶部圆点旋转（⇧ 吸附 15°）；按住 ⌥ 改的是框本身。", "On the page: drag to move, sides for width, corners for size, the dot to rotate (⇧ snaps to 15°); hold ⌥ to edit the box itself."))}</div>
    </>
  );
}

function CleanTab({ r, number, chapter }: { r: Region; number?: number; chapter: ChapterApi }) {
  const t = useT();
  const toast = useToast();
  const ai = useAiServices();
  const run = (method: "auto" | "nano_banana" | "glow") =>
    chapter.runJob("clean", () => post<JobStatus>("/chapters/clean/regions", { path: chapter.path, regionIds: [r.id], method })).then((e) => e && toast({ text: t("去字失败", "Cleaning failed"), detail: e, error: true }));
  const restore = () =>
    chapter.runJob("clean", () => post<JobStatus>("/chapters/clean/restore", { path: chapter.path, regionIds: [r.id] })).then((e) => e && toast({ text: t("还原失败", "Restore failed"), detail: e, error: true }));
  const method = { auto: t("自动", "Automatic"), nano_banana: t("AI 重画", "AI redraw"), glow: t("发光字", "Glowing text") }[r.cleanMethod ?? "auto"];
  return (
    <>
      <div className="insp-head">
        <b>#{number}</b>
      </div>
      <div className="kv">
        <span>{t("方式", "Method")}</span>
        <span>{method}</span>
      </div>
      <Field label={t("重新去字", "Clean again")}>
        <div className="row wrap">
          <button className="btn small" disabled={!!chapter.running} onClick={() => run("auto")}>
            {t("默认方式", "Default")}
          </button>
          <button className="btn small" disabled={!!chapter.running || !ai.erasing} title={ai.erasing ? t("在设置 → 翻译服务里可以换", "Can be changed in Settings") : t("未配置 AI 重画：在设置 → 翻译服务里填写 Gemini 或阿里云百炼的 API Key", "No AI redraw service: add a Gemini or Alibaba Model Studio key in Settings")} onClick={() => run("nano_banana")}>
            {ai.erasing ? t(`AI 重画（${erasingName(ai.erasing, t)}）`, `AI redraw (${erasingName(ai.erasing, t)})`) : t("AI 重画（未配置）", "AI redraw (not set up)")}
          </button>
          <button className="btn small" disabled={!!chapter.running} onClick={() => run("glow")}>
            {t("发光字", "Glowing text")}
          </button>
        </div>
      </Field>
      <Field label={t("还原", "Restore")}>
        <div className="row wrap">
          <button className="btn small" disabled={!!chapter.running} onClick={restore}>
            {t("整个框还原为原图", "Back to the original")}
          </button>
        </div>
      </Field>
      <div className="note">{t("字没去干净：用左上角的「画笔修补」（P）涂抹残留。", "Leftovers: paint them with the brush (P).")}</div>
    </>
  );
}

function SfxCandidates({ r, onPick }: { r: Region; onPick: (zh: string) => void }) {
  const t = useT();
  const { state, edit } = useSfxDictionary();
  const word = (r.sfxReading || r.sfxRead || r.sourceText || "").replace(/[\s.…~!?！？]+/g, "");
  if (!word) return null;
  const found = (state?.entries ?? []).filter((e) => e.ko.replace(/[\s.…~!?！？]+/g, "") === word);
  const current = (r.translation ?? "").trim();
  const known = found.some((e) => e.zh === current);
  return (
    <Field label={t(`词表里的「${word}」`, `“${word}” in the dictionary`)} right={t("点选改译文", "Click to use")}>
      <div className="cand">
        {found.map((e) => (
          <button key={e.zh} className={e.zh === current ? "on" : ""} title={e.meaning} onClick={() => onPick(e.zh)}>
            {e.zh}
            <small>{e.origin === "user" ? t("我加的", "mine") : t("内置", "built-in")}</small>
          </button>
        ))}
        {!found.length && <span className="muted small">{t("词表里还没有", "Not in the dictionary yet")}</span>}
      </div>
      {current && !known && (
        <button className="btn small" style={{ alignSelf: "flex-start" }} onClick={() => edit([{ op: "upsert", ko: word, zh: current, meaning: "" }])}>
          {t(`记入词表：${word} → ${current}`, `Add: ${word} → ${current}`)}
        </button>
      )}
    </Field>
  );
}

function TextTab({ r, number, chapter, onLive, manual }: { r: Region; number?: number; chapter: ChapterApi; onLive?: (e: LiveEdit) => void; manual?: boolean }) {
  const t = useT();
  const toast = useToast();
  const update = (fields: Partial<Extract<Op, { op: "update" }>>) => chapter.send([{ op: "update", id: r.id, ...fields } as Op]);
  const redo = (step: "draft" | "polish") => chapter.runStep(step, [r.id]).then((e) => e && toast({ text: t("重做失败", "Failed"), detail: e, error: true }));
  const sfx = r.kind === "sfx";
  const ai = useAiServices();
  // Two separate things: the kind (dialogue / caption / SFX) gives the style; the glyphs (print /
  // drawn) say how the text is read. Before OCR ran an SFX counts as drawn.
  const glyphs = r.glyphs ?? (sfx ? "drawn" : "print");
  const drawn = glyphs === "drawn";
  // By default from the source text; from the picture when chosen (or translated so before), by
  // the service named or, for "picture", the settings' one.
  const fromPicture = sfx && drawn && (r.translateFrom ? r.translateFrom !== "text" : !!r.sfxTranslator);
  const named = (v: string | null | undefined): Provider | null => (v === "gemini" || v === "qwen" ? v : null);
  const reader: Provider | null = fromPicture ? (named(r.translateFrom) ?? (r.translateFrom ? ai.seeing : named(r.sfxTranslator) ?? ai.seeing)) : null;
  const usable = PROVIDERS.filter((p) => ai.has[p]);
  const shownReader = reader && !usable.includes(reader) ? ai.seeing : reader; // its key was removed: the engine falls back so
  const reread = () => chapter.runStep("ocr", [r.id]).then((e) => e && toast({ text: t("识别失败", "Reading failed"), detail: e, error: true }));
  return (
    <>
      <div className="insp-head">
        <b>#{number}</b>
        <span className="pill info">{kindName(r.kind, t)}</span>
        <span className="pill">{drawn ? t("变形字", "Drawn") : t("印刷体", "Print")}</span>
      </div>
      {/* The kind can still change after the review (a caption that is really an SFX). */}
      <Field label={t("类型", "Kind")} right={t("决定排字样式", "gives the style")}>
        <KindPicker kind={r.kind} onPick={(k) => k !== r.kind && update({ kind: k })} />
      </Field>
      {!manual && (
        <Field
          label={t("字形", "Glyphs")}
          right={r.glyphsEdited ? t("手动", "set by hand") : r.glyphs ? t("识别时自动判断", "found by OCR") : t("还没识别", "not read yet")}
        >
          <GlyphPicker glyphs={glyphs} onPick={(g) => update({ glyphs: g })} />
          <div className="row wrap">
            <button className="btn small" disabled={!!chapter.running} title={t("按现在的字形重新识别这一个框（会替换原文）", "Read this box again as set (replaces the source)")} onClick={reread}>
              {t("重新识别", "Read again")}
            </button>
          </div>
          <div className="muted small">{drawn ? t("手写、美术字：用变形字模型识别，可以选看图翻译", "Hand-lettered or stylised: read by the handwriting model") : t("普通字体：用文字识别读原文", "A regular font: read by the text OCR")}</div>
        </Field>
      )}
      <Field label={t("原文", "Source")} right={r.ocrConfidence != null ? t(`识别置信 ${r.ocrConfidence.toFixed(2)}`, `OCR ${r.ocrConfidence.toFixed(2)}`) : r.textEdited ? t("手改", "edited") : ""}>
        <TextField value={r.sourceText ?? ""} placeholder={t("还没识别", "Not read yet")} onSave={(v) => update({ sourceText: v })} />
      </Field>
      {!manual && sfx && drawn && (
        <Field label={t("翻译依据", "Translate from")}>
          <div className="seg">
            <button className={!fromPicture ? "on" : ""} onClick={() => fromPicture && update({ translateFrom: "text" })}>
              {t("按原文翻译", "The source text")}
            </button>
            {/* One per service that has a key: none set up, none shown. */}
            {usable.length > 0 && <span className="seg-label">{t("看图翻译：", "Picture:")}</span>}
            {usable.map((p) => (
              <button key={p} className={shownReader === p ? "on" : ""} title={t(`用${seeingName(p, t)}看图翻译`, `Translated from the picture by ${seeingName(p, t)}`)} onClick={() => shownReader !== p && update({ translateFrom: p })}>
                {seeingName(p, t)}
              </button>
            ))}
          </div>
          {ai.loaded && !usable.length && <div className="muted small">{t("要看图翻译，先在设置里填写 Gemini 或阿里云百炼的 API Key", "To translate from the picture, add a Gemini or Alibaba Model Studio key in Settings")}</div>}
          <div className="muted small">
            {fromPicture
              ? t("初译时把这个拟声词连同画面发给 AI，读出并翻译（原文只作参考）", "At draft time the AI reads it from the picture and translates it")
              : t("默认：按上面填写的原文翻译（润色时由 DeepSeek 结合上下文翻译）", "Default: translated from the source above at polish time")}
          </div>
        </Field>
      )}
      {sfx && (
        <div className="kv">
          {r.sfxRead && (
            <>
              <span>{t("变形字读出", "Read")}</span>
              <span>
                {r.sfxRead}
                {r.sfxReadRaw && r.sfxReadRaw !== r.sfxRead ? ` (${r.sfxReadRaw})` : ""}
              </span>
            </>
          )}
          {r.sfxReading && (
            <>
              <span>{t("拟声词", "SFX")}</span>
              <span>{r.sfxReading}</span>
            </>
          )}
          {r.sfxTranslator && (
            <>
              <span>{t("翻译", "By")}</span>
              <span>{r.sfxTranslator === "gemini" ? t("Gemini 看图", "Gemini (picture)") : r.sfxTranslator === "qwen" ? t("千问看图", "Qwen (picture)") : r.sfxTranslator}</span>
            </>
          )}
        </div>
      )}
      {!fromPicture && !manual && (
        <Field label={t("初译", "Draft")} right={r.draftEdited ? t("手改", "edited") : ""}>
          <TextField value={r.draftText ?? ""} placeholder={t("还没初译", "No draft yet")} onSave={(v) => update({ draftText: v })} />
        </Field>
      )}
      {r.sfxHint && (
        <div className="note amber col">
          <span>
            <b>{t("疑似拟声词：", "Maybe an SFX: ")}</b>
            {hintReason(r, t)}
            {t("。确认之前按", ". Until you decide it is lettered as ")}
            {kindName(r.kind, t)}
            {t("翻译和排字。", ".")}
          </span>
          <div className="row">
            <button className="btn small" onClick={() => update({ kind: "sfx", sfxHint: false })}>
              {t("是拟声词", "It is an SFX")}
            </button>
            <button className="btn small" onClick={() => update({ sfxHint: false })}>
              {t(`不是，按${kindName(r.kind, t)}`, `No, keep it as ${kindName(r.kind, t)}`)}
            </button>
          </div>
        </div>
      )}
      {sfx && !manual && r.translation && r.sfxGuessed && (
        <div className="note amber col">
          <span>{t("这个译文是按读音猜的（画面没读出来），对照原图看一下。", "This translation was guessed from the sound (the picture was not read): check it against the page.")}</span>
          <div className="row">
            <button className="btn small" onClick={() => update({ sfxConfirmed: true })}>
              <Icon name="check" /> {t("没问题，确认", "Fine, confirm")}
            </button>
            <span className="muted small">{t("不对就直接改下面的译文，或点选词表里的", "Otherwise edit it below or pick one from the list")}</span>
          </div>
        </div>
      )}
      {sfx && <SfxCandidates r={r} onPick={(zh) => update({ translation: zh })} />}
      <Field label={t("译文", "Translation")} right={r.translationEdited ? <span className="pill">{t("手改", "Edited")}</span> : r.polishChange ? <span className="pill accent">{t("润色", "Polished")}</span> : null}>
        <TextField
          main
          value={r.translation ?? ""}
          placeholder={t("还没翻译", "Not translated yet")}
          onSave={(v) => update({ translation: v })}
          onLive={(text) => onLive?.(text === null ? { id: r.id, fields: {}, cancel: true } : { id: r.id, fields: { translation: text, translationEdited: true } })}
        />
      </Field>
      {r.polishNote && <div className="note warn">{r.polishNote}</div>}
      {r.polishChange && <div className="note">{t("润色说明：", "Polish: ")}{r.polishChange}</div>}
      {r.polishMeaning && <div className="muted small">{r.polishMeaning}</div>}
      {manual ? (
        <div className="muted small">{t("人工翻译：对照原图在上面填写译文，画面会跟着排出来。", "Translated by hand: type the translation above; the page follows.")}</div>
      ) : (
      <Field label={t("只重做这一句", "Redo just this one")}>
        <div className="row">
          {!fromPicture && (
            <button className="btn small" disabled={!!chapter.running || !r.sourceText} onClick={() => redo("draft")}>
              {t("重新初译", "Draft again")}
            </button>
          )}
          <button className="btn small" disabled={!!chapter.running || !r.sourceText} onClick={() => redo("polish")}>
            {t("重新润色", "Polish again")}
          </button>
          {fromPicture && (
            <button
              className="btn small"
              disabled={!!chapter.running || (ai.loaded && !ai.seeing)}
              onClick={() => chapter.runStep("draft", [r.id]).then((e) => e && toast({ text: t("失败", "Failed"), detail: e, error: true }))}
            >
              {t("看图再译一次", "Read the picture again")}
            </button>
          )}
          {sfx && (
            <button
              className="btn small"
              disabled={!!chapter.running || (ai.loaded && !ai.has.gemini)}
              title={
                ai.loaded && !ai.has.gemini
                  ? t("需要 Gemini 的 API Key（千问目前标不准位置）", "Needs a Gemini API key (Qwen cannot place them yet)")
                  : t("原图里同一个拟声词画了好几处时（如满画面的 짝짝）：用 Gemini 看图找出每一处，拆成多个框，各排一份译文", "Drawn in several places: Gemini finds each, one box per place")
              }
              onClick={() =>
                chapter
                  .runJob("draft", () => post<JobStatus>("/chapters/sfx/spots", { path: chapter.path, regionIds: [r.id] }))
                  .then((e) => e && e !== STOPPED && toast({ text: t("没有拆分", "Not split"), detail: e, error: true }))
              }
            >
              {t("按原图位置重复", "Repeat where drawn")}
            </button>
          )}
        </div>
      </Field>
      )}
    </>
  );
}

export function Inspector({
  r,
  number,
  chapter,
  onNext,
  onPrev,
  onDelete,
  work,
  onLive,
  workflow = "ai",
}: {
  r: Region | null;
  number?: number;
  chapter: ChapterApi;
  onNext: () => void;
  onPrev: () => void;
  onDelete: (id: string) => void;
  work: Work;
  onLive?: (e: LiveEdit) => void;
  workflow?: "ai" | "manual";
}) {
  const t = useT();
  const [tab, setTab] = useState<Tab>("text");
  return (
    <aside className="right">
      <div className="tabs">
        {(
          [
            ["text", r?.kind === "sfx" ? t("拟声词", "SFX") : t("文本", "Text")],
            ["type", t("排字", "Lettering")],
            ["clean", t("去字", "Cleaning")],
          ] as [Tab, string][]
        ).map(([k, label]) => (
          <button key={k} className={k === tab ? "on" : ""} onClick={() => setTab(k)}>
            {label}
          </button>
        ))}
      </div>
      <div className="insp" key={r?.id ?? "none"}>
        {!r && <div className="muted">{t("在左边列表或图上点一个框。", "Pick a region in the list or on the page.")}</div>}
        {r && tab === "text" && <TextTab r={r} number={number} chapter={chapter} onLive={onLive} manual={workflow === "manual"} />}
        {r && tab === "type" && <TypeTab r={r} number={number} chapter={chapter} work={work} />}
        {r && tab === "clean" && <CleanTab r={r} number={number} chapter={chapter} />}
      </div>
      <div className="insp-foot">
        {r ? (
          <button className="btn small ghost danger" title={t("删除这个框（⌫，可撤销）", "Delete this box (⌫, undoable)")} onClick={() => onDelete(r.id)}>
            {t("删除", "Delete")} <span className="kbd">⌫</span>
          </button>
        ) : (
          <span className="muted small">{t("↑↓ 上一个 / 下一个", "↑↓ previous / next")}</span>
        )}
        <div className="row">
          <button className="btn small ghost" onClick={onPrev}>
            ↑
          </button>
          <button className="btn small ghost" onClick={onNext}>
            ↓
          </button>
        </div>
      </div>
    </aside>
  );
}
