// The editor's side panels: the region list (left) and the inspector (right).
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { post } from "../api";
import type { JobStatus } from "../contract/job_status";
import { useT, type T } from "../i18n";
import { useSfxDictionary } from "../pages/SfxDictionary";
import { Icon, useToast } from "../ui";
import { type ChapterApi, type Op, type Region, type Style } from "./chapter";

export function kindName(kind: Region["kind"], t: T): string {
  return { bubble: t("对白", "Dialogue"), text: t("旁白", "Caption"), sfx: t("拟声词", "SFX") }[kind];
}

/** Why a region wants a person's look, if it does. */
export function attention(r: Region, reviewing: boolean, t: T): [string, string] | null {
  if (reviewing) return r.review !== "confirmed" ? ["amber", t("待确认", "To confirm")] : null;
  if (r.sfxHint) return ["amber", t("疑似拟声", "Maybe SFX")];
  if (r.kind === "sfx" && (r.sfxGuessed || !r.translation)) return ["amber", t("待确认", "To confirm")];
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
}: {
  regions: Region[];
  numbers: Map<string, number>;
  selected: string | null;
  onSelect: (id: string) => void;
  reviewing: boolean;
  collapsed: boolean;
  onCollapse: (c: boolean) => void;
  onAdd?: () => void;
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
              <span className="tag">{tag && <span className={`pill ${tag[0]}`}>{tag[1]}</span>}</span>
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
function TextField({ value, onSave, main, placeholder, rows }: { value: string; onSave: (v: string) => void; main?: boolean; placeholder?: string; rows?: number }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const save = () => text !== value && onSave(text);
  return (
    <textarea
      className={main ? "ta main" : "ta"}
      rows={rows ?? Math.min(6, Math.max(2, text.split("\n").length))}
      value={text}
      placeholder={placeholder}
      onChange={(e) => setText(e.target.value)}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          save();
          (e.target as HTMLTextAreaElement).blur();
        }
        if (e.key === "Escape") {
          setText(value);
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

export function ReviewInspector({ r, number, chapter, onNext }: { r: Region | null; number?: number; chapter: ChapterApi; onNext: () => void }) {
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
            <Field label={t("类型", "Kind")}>
              <div className="seg">
                {(["bubble", "text", "sfx"] as const).map((k, i) => (
                  <button key={k} className={r.kind === k ? "on" : ""} onClick={() => chapter.send([{ op: "update", id: r.id, kind: k }])}>
                    {kindName(k, t)} <span className="kbd">{i + 1}</span>
                  </button>
                ))}
              </div>
            </Field>
            <div className="kv">
              <span>{t("来源", "Origin")}</span>
              <span>{r.origin === "manual" ? t("手动画的框", "Drawn by hand") : t("自动检测", "Detected")}</span>
              <span>{t("检测置信", "Score")}</span>
              <span>{r.score?.toFixed(2) ?? "—"}</span>
              <span>{t("框", "Box")}</span>
              <span>{r.bubbleBox ? t("气泡框", "bubble") : ""} {r.textBox ? t("文字框", "text") : ""}</span>
            </div>
            <div className="note">{t("审查只看框：位置、类型对不对，漏掉的字补画框，误检的删掉。文字内容在「识别」之后再改。", "Review checks the boxes only: their kind and place. Draw what was missed, delete false ones. Text comes after OCR.")}</div>
            <div className="row">
              <button
                className="btn small"
                onClick={() => {
                  chapter.send([{ op: "update", id: r.id, review: "confirmed" }]);
                  onNext();
                }}
              >
                <Icon name="check" /> {t("确认", "Confirm")} <span className="kbd">⏎</span>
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

function ColorCtl({ label, value, onChange, allowNone }: { label: string; value: string | null | undefined; onChange: (v: string | null) => void; allowNone?: boolean }) {
  const t = useT();
  const set = value != null;
  return (
    <div className="ctrl">
      <label>{label}</label>
      <div className={set ? "in set" : "in"}>
        <input type="color" value={value && value !== "none" ? value : "#141414"} onChange={(e) => onChange(e.target.value)} />
        <span className="grow small">{value === "none" ? t("无", "None") : (value ?? t("自动", "Auto"))}</span>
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

function TypeTab({ r, number, chapter }: { r: Region; number?: number; chapter: ChapterApi }) {
  const t = useT();
  const style: Style = r.typeset ?? {};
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
          {t("空白 = 自动 · 橙框 = 你设的", "Blank = automatic · orange = yours")}
        </span>
      </div>
      <div className="grid2">
        <NumberCtl label={t("字号", "Size")} value={style.size} auto={t("自动", "auto")} unit="px" onChange={(v) => setField("size", v)} />
        <NumberCtl label={t("宽度", "Width")} value={style.width} auto={t("自动", "auto")} unit="px" onChange={(v) => setField("width", v)} />
        <NumberCtl label={t("行距", "Line spacing")} value={style.lineSpacing} auto="1.2" step={0.05} onChange={(v) => setField("lineSpacing", v)} />
        <NumberCtl label={t("旋转", "Rotation")} value={style.rotation} auto="0" unit="°" onChange={(v) => setField("rotation", v)} />
        <NumberCtl label={t("左右移动", "Move x")} value={style.offsetX} auto="0" unit="px" onChange={(v) => setField("offsetX", v)} />
        <NumberCtl label={t("上下移动", "Move y")} value={style.offsetY} auto="0" unit="px" onChange={(v) => setField("offsetY", v)} />
        <ColorCtl label={t("颜色", "Colour")} value={style.color} onChange={(v) => setField("color", v)} />
        <NumberCtl label={t("不透明度", "Opacity")} value={style.opacity} auto="1" step={0.05} onChange={(v) => setField("opacity", v)} />
        <ColorCtl label={t("描边", "Outline")} value={style.strokeColor} allowNone onChange={(v) => setField("strokeColor", v)} />
        <NumberCtl label={t("描边粗细", "Outline width")} value={style.strokeWidth} auto={t("自动", "auto")} step={0.01} onChange={(v) => setField("strokeWidth", v)} />
      </div>
      {style.lines && (
        <Field label={t("固定的断行", "Fixed line breaks")} right={<a onClick={() => setField("lines", null)}>{t("取消固定", "Unfix")}</a>}>
          <div className="ta">{style.lines.join(" / ")}</div>
        </Field>
      )}
      <div className="row">
        <button className="btn small" disabled={!r.typeset} onClick={() => chapter.send([{ op: "update", id: r.id, clearTypeset: true }])}>
          {t("全部恢复自动", "All automatic")}
        </button>
      </div>
      <div className="note">{t("在译图上拖文字可以移动，拖侧边改宽度、拖角改字号、拖顶部圆点旋转（下一步加入）。", "On the page: drag to move, sides for width, corners for size, the dot to rotate (next).")}</div>
    </>
  );
}

function CleanTab({ r, number, chapter }: { r: Region; number?: number; chapter: ChapterApi }) {
  const t = useT();
  const toast = useToast();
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
          <button className="btn small" disabled={!!chapter.running} title={t("Nano Banana 或千问，在设置里选", "Nano Banana or Qwen, chosen in Settings")} onClick={() => run("nano_banana")}>
            {t("AI 重画", "AI redraw")}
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
      <div className="note">{t("字没去干净：用左上角的「画笔修补」涂抹残留（下一步加入）。", "Leftovers: paint them with the brush (next).")}</div>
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

function TextTab({ r, number, chapter }: { r: Region; number?: number; chapter: ChapterApi }) {
  const t = useT();
  const toast = useToast();
  const update = (fields: Partial<Extract<Op, { op: "update" }>>) => chapter.send([{ op: "update", id: r.id, ...fields } as Op]);
  const redo = (step: "draft" | "polish") => chapter.runStep(step, [r.id]).then((e) => e && toast({ text: t("重做失败", "Failed"), detail: e, error: true }));
  const sfx = r.kind === "sfx";
  return (
    <>
      <div className="insp-head">
        <b>#{number}</b>
        <span className="pill info">{kindName(r.kind, t)}</span>
        {r.sfxHint && (
          <>
            <button className="btn small" onClick={() => update({ kind: "sfx", sfxHint: false })}>
              {t("改为拟声词", "Make it SFX")}
            </button>
            <button className="btn small ghost" onClick={() => update({ sfxHint: false })}>
              {t("不是拟声词", "Not SFX")}
            </button>
          </>
        )}
      </div>
      <Field label={t("原文", "Source")} right={r.ocrConfidence != null ? t(`识别置信 ${r.ocrConfidence.toFixed(2)}`, `OCR ${r.ocrConfidence.toFixed(2)}`) : r.textEdited ? t("手改", "edited") : ""}>
        <TextField value={r.sourceText ?? ""} placeholder={t("还没识别", "Not read yet")} onSave={(v) => update({ sourceText: v })} />
      </Field>
      {sfx && (
        <div className="kv">
          {r.sfxRead && (
            <>
              <span>{t("看图读出", "Read")}</span>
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
      {!sfx && (
        <Field label={t("初译", "Draft")} right={r.draftEdited ? t("手改", "edited") : ""}>
          <TextField value={r.draftText ?? ""} placeholder={t("还没初译", "No draft yet")} onSave={(v) => update({ draftText: v })} />
        </Field>
      )}
      {sfx && <SfxCandidates r={r} onPick={(zh) => update({ translation: zh })} />}
      <Field label={t("译文", "Translation")} right={r.translationEdited ? <span className="pill">{t("手改", "Edited")}</span> : r.polishChange ? <span className="pill accent">{t("润色", "Polished")}</span> : null}>
        <TextField main value={r.translation ?? ""} placeholder={t("还没翻译", "Not translated yet")} onSave={(v) => update({ translation: v })} />
      </Field>
      {r.polishNote && <div className="note warn">{r.polishNote}</div>}
      {r.polishChange && <div className="note">{t("润色说明：", "Polish: ")}{r.polishChange}</div>}
      {r.polishMeaning && <div className="muted small">{r.polishMeaning}</div>}
      <Field label={t("只重做这一句", "Redo just this one")}>
        <div className="row">
          {!sfx && (
            <button className="btn small" disabled={!!chapter.running || !r.sourceText} onClick={() => redo("draft")}>
              {t("重新初译", "Draft again")}
            </button>
          )}
          <button className="btn small" disabled={!!chapter.running || !r.sourceText} onClick={() => redo("polish")}>
            {t("重新润色", "Polish again")}
          </button>
          {sfx && (
            <button
              className="btn small"
              disabled={!!chapter.running}
              onClick={() => chapter.runStep("draft", [r.id]).then((e) => e && toast({ text: t("失败", "Failed"), detail: e, error: true }))}
            >
              {t("看图再译一次", "Read the picture again")}
            </button>
          )}
        </div>
      </Field>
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
}: {
  r: Region | null;
  number?: number;
  chapter: ChapterApi;
  onNext: () => void;
  onPrev: () => void;
  onDelete: (id: string) => void;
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
        {r && tab === "text" && <TextTab r={r} number={number} chapter={chapter} />}
        {r && tab === "type" && <TypeTab r={r} number={number} chapter={chapter} />}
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
