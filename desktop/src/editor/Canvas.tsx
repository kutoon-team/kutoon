// The chapter as one long strip: one column, or two side by side (original next to the translation)
// scrolling and zooming together. Only the slices near the viewport load their image.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { api, post, renderSlice } from "../api";
import type { LetteringBox, LetteringState } from "../contract/lettering_state";
import { useT } from "../i18n";
import { Icon } from "../ui";
import { boxOf, sliceAt, type Box, type Layout, type Region, type Style } from "./chapter";
import { BoxDrawer, BoxEditor, TextBoxEditor, TextLayer } from "./Handles";
import { matrix3d, sizeOf, type Quad } from "./quad";

export type View = "original" | "clean" | "translated";
export type Tool = "select" | "box" | "brush" | "hand";
export interface LiveEdit {
  id: string;
  fields: Partial<Region>;
  cancel?: boolean;
}

/** A band of a slice rendered while a text is dragged (strip coordinates). */
interface Band {
  index: number;
  top: number;
  height: number;
  url: string;
  /** Shown until the slice is re-rendered past this key. */
  key: string;
}

const GAP = 28; // between the two columns
const MARGIN = 40; // around the strip
const MAX_COLUMN = 760; // px: "fit width" stops here

export interface CanvasProps {
  path: string;
  layout: Layout;
  regions: Region[];
  revision: number | string;
  cleanVersion: string | null;
  views: View[];
  peek: boolean;
  selected: string | null;
  onSelect: (id: string | null) => void;
  /** Right-click on a region (screen coordinates). */
  onRegionMenu: (id: string, x: number, y: number) => void;
  zoom: number | "fit";
  onZoom: (z: number | "fit") => void;
  showBoxes: boolean;
  /** Numbers shown on the boxes (reading order). */
  numbers: Map<string, number>;
  tools?: ReactNode;
  tool: Tool;
  /** A text's lettering changed by hand on the page (one undoable edit). */
  onTypeset: (id: string, style: Style) => void;
  /** A region's box moved or resized. */
  onBox: (id: string, box: Box) => void;
  /** A region's box turned or distorted (null: upright again, as `box`). */
  onShape: (id: string, quad: Quad | null, box: Box) => void;
  /** A bubble's text box (what is erased) moved or resized. */
  onTextBox: (id: string, box: Box) => void;
  /** A new box drawn. */
  onDraw: (box: Box) => void;
  /** A text being typed in the inspector, previewed before it is saved. */
  liveEdit?: LiveEdit | null;
  /** Brush layer (去字 touch-ups), drawn over the page when the brush is the tool. */
  brush?: (scale: number, stripEl: () => HTMLElement | null) => ReactNode;
}

interface Live {
  letter: LetteringBox | null;
  /** ⌥ held: edit the region's box, not its text. */
  boxMode: boolean;
  bands: Band[];
  preview: (style: Style) => void;
  commit: (style: Style) => void;
}

/** Translated slices, re-rendered by the engine when the regions or the clean images change. */
function useTranslated(path: string, key: string, visible: number[], enabled: boolean) {
  const [urls, setUrls] = useState<Record<number, { key: string; url: string }>>({});
  const pending = useRef(new Set<string>());
  useEffect(() => {
    if (!enabled) return;
    const timer = setTimeout(() => {
      for (const index of visible) {
        const id = `${index}:${key}`;
        if (urls[index]?.key === key || pending.current.has(id)) continue;
        pending.current.add(id);
        renderSlice(path, index)
          .then((blob) => {
            const url = URL.createObjectURL(blob);
            setUrls((u) => {
              if (u[index]) URL.revokeObjectURL(u[index].url);
              return { ...u, [index]: { key, url } };
            });
          })
          .catch(() => undefined)
          .finally(() => pending.current.delete(id));
      }
    }, 120);
    return () => clearTimeout(timer);
  }, [path, key, visible.join(","), enabled]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => Object.values(urls).forEach((u) => URL.revokeObjectURL(u.url)), [path]); // eslint-disable-line react-hooks/exhaustive-deps
  return urls;
}

function Column({
  props,
  view,
  scale,
  visible,
  translated,
  handles,
  live,
}: {
  props: CanvasProps;
  view: View;
  scale: number;
  visible: Set<number>;
  translated: Record<number, { key: string; url: string }>;
  handles: boolean;
  live: Live;
}) {
  const { layout, path, regions, selected, onSelect, cleanVersion, showBoxes, numbers, tool } = props;
  // Space held (peek): the same page without the boxes and handles, to see it as it will look.
  const shown: View = view;
  const ref = useRef<HTMLDivElement>(null);
  const stripEl = () => ref.current;
  const region = regions.find((r) => r.id === selected) ?? null;
  const bands = shown === "translated" ? live.bands.filter((b) => translated[b.index]?.key === b.key) : [];
  const editing = !props.peek && region && tool === "select";
  return (
    <div
      ref={ref}
      className={`strip tool-${tool}`}
      style={{ width: layout.width * scale, height: layout.height * scale }}
      onMouseDown={(e) => e.target === e.currentTarget && onSelect(null)}
      onContextMenu={(e) => {
        const el = e.target as HTMLElement;
        const id = el.closest<HTMLElement>("[data-rid]")?.dataset.rid ?? (el.closest(".text-layer, .box-editor") ? selected : null);
        if (!id) return;
        e.preventDefault();
        onSelect(id);
        props.onRegionMenu(id, e.clientX, e.clientY);
      }}
    >
      {layout.slices.map((s) => {
        let src: string | undefined;
        if (visible.has(s.index)) {
          if (shown === "original") src = api.imageUrl(path, s.index, "original");
          // Before any 去字 the cleaned page is still the original.
          else if (shown === "clean") src = cleanVersion ? api.imageUrl(path, s.index, "clean", hash(cleanVersion)) : api.imageUrl(path, s.index, "original");
          else src = translated[s.index]?.url ?? (cleanVersion ? api.imageUrl(path, s.index, "clean", hash(cleanVersion)) : api.imageUrl(path, s.index, "original"));
        }
        return (
          <div key={s.index} className="slice" style={{ top: s.offsetY * scale, height: s.stripHeight * scale }} onMouseDown={() => onSelect(null)}>
            {src && <img src={src} draggable={false} alt="" />}
          </div>
        );
      })}
      {bands.map((b) => (
        <img key={b.index} className="band" src={b.url} alt="" style={{ top: b.top * scale, height: b.height * scale }} />
      ))}
      {showBoxes &&
        regions.map((r) => {
          const [x0, y0, x1, y1] = boxOf(r);
          const isSel = r.id === selected;
          const cls = ["rbox", `k-${r.kind}`, r.review !== "confirmed" ? "pending" : "", isSel ? "sel" : ""].join(" ");
          // A turned or distorted box: the outline mapped onto its corners.
          const q = r.quad ? (r.quad.map(([x, y]) => [x * scale, y * scale]) as Quad) : null;
          const [qw, qh] = q ? sizeOf(q) : [0, 0];
          return (
            <div
              key={r.id}
              data-rid={r.id}
              className={cls}
              style={
                q
                  ? { left: 0, top: 0, width: qw, height: qh, transformOrigin: "0 0", transform: matrix3d(qw, qh, q) }
                  : { left: x0 * scale, top: y0 * scale, width: (x1 - x0) * scale, height: (y1 - y0) * scale }
              }
              onMouseDown={(e) => {
                e.stopPropagation();
                // Where bubbles overlap, a click on one's text picks that one (its outline reaches
                // over the other's letters).
                const strip = ref.current!.getBoundingClientRect();
                const px = (e.clientX - strip.left) / scale;
                const py = (e.clientY - strip.top) / scale;
                const inside = (b: number[] | null | undefined) => !!b && px >= b[0] && px <= b[2] && py >= b[1] && py <= b[3];
                const owner = inside(r.textBox) ? null : regions.find((o) => o.id !== r.id && inside(o.textBox));
                onSelect(owner ? owner.id : r.id);
              }}
            >
              <span className="lbl">{numbers.get(r.id)}</span>
              {/* A bubble's own text (what is erased): its outline may reach over a neighbour's. */}
              {!q && r.kind === "bubble" && r.bubbleBox && r.textBox && (
                <i className="rtext" style={{ left: (r.textBox[0] - x0) * scale, top: (r.textBox[1] - y0) * scale, width: (r.textBox[2] - r.textBox[0]) * scale, height: (r.textBox[3] - r.textBox[1]) * scale }} />
              )}
            </div>
          );
        })}
      {/* Over the lettered text, the box keeps its handles and is moved by its outline (inside: the text). */}
      {editing && handles && shown === "translated" && live.letter && !live.boxMode && (
        <BoxEditor key={`b${region.id}`} edges region={region} box={boxOf(region)} scale={scale} stripEl={stripEl} onCommit={(b) => props.onBox(region.id, b)} onShape={(q, b) => props.onShape(region.id, q, b)} />
      )}
      {editing && handles && shown === "translated" && live.letter && !live.boxMode && (
        <TextLayer key={region.id} base={live.letter} style={region.typeset ?? {}} scale={scale} stripEl={stripEl} onPreview={live.preview} onCommit={live.commit} />
      )}
      {/* The box itself: on the original or cleaned page; on the translated page when no text is
          drawn yet (an untranslated SFX) or while ⌥ is held. */}
      {editing && (shown !== "translated" || !live.letter || live.boxMode) && <BoxEditor key={region.id} region={region} box={boxOf(region)} scale={scale} stripEl={stripEl} onCommit={(b) => props.onBox(region.id, b)} onShape={(q, b) => props.onShape(region.id, q, b)} />}
      {editing && (shown !== "translated" || !live.letter || live.boxMode) && !region.quad && region.kind === "bubble" && region.bubbleBox && region.textBox && (
        <TextBoxEditor key={`t${region.id}`} box={region.textBox as Box} bubble={region.bubbleBox as Box} scale={scale} onCommit={(b) => props.onTextBox(region.id, b)} />
      )}
      {tool === "box" && !props.peek && <BoxDrawer scale={scale} stripEl={stripEl} onDraw={props.onDraw} />}
      {/* The brush repairs the cleaned page whatever is shown: paint over the original letters, or
          see the result in place on the translated page; the marks show in both columns. */}
      {tool === "brush" && !props.peek && props.brush?.(scale, stripEl)}
    </div>
  );
}

function hash(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return Math.abs(h);
}

export function Canvas(props: CanvasProps) {
  const t = useT();
  const { layout, views, zoom, onZoom, selected, regions } = props;
  const scroller = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 800, height: 600 });
  const [scroll, setScroll] = useState(0);
  const columns = views.length;
  // Fit the width, but no wider than a comfortable reading column.
  // 2 px to spare: a fit to the exact pixel overflows by a fraction on a scaled display, and
  // Windows then shows a horizontal scroll bar (macOS hides it).
  const fit = Math.max(0.05, Math.min(MAX_COLUMN, (size.width - 2 * MARGIN - (columns - 1) * GAP - 2) / columns) / layout.width);
  const scale = zoom === "fit" ? Math.min(fit, 1) : zoom;

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setSize({ width: el.clientWidth, height: el.clientHeight }));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // The strip row at the middle of the view is kept there when the zoom, the view (original,
  // translated, side by side) or the panels around change: measured on the strip itself, so a
  // column heading or a different engine's scroll handling cannot move what the user looks at.
  const anchorRow = useRef<number | null>(null);
  const stripTop = (el: HTMLElement) => {
    const strip = el.querySelector<HTMLElement>(".strip");
    return strip ? strip.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop : MARGIN;
  };
  const rememberCentre = () => {
    const el = scroller.current;
    if (el) anchorRow.current = (el.scrollTop + el.clientHeight / 2 - stripTop(el)) / lastScale.current;
  };
  const lastScale = useRef(scale);
  const viewKey = `${views.join(",")}:${scale}:${size.width}`;
  useLayoutEffect(() => {
    const el = scroller.current;
    lastScale.current = scale;
    if (!el || anchorRow.current === null) return;
    el.scrollTop = anchorRow.current * scale + stripTop(el) - el.clientHeight / 2;
  }, [viewKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // Bring the selected region into view.
  useEffect(() => {
    const el = scroller.current;
    const r = regions.find((x) => x.id === selected);
    if (!el || !r) return;
    const [, y0, , y1] = boxOf(r);
    const top = y0 * scale + MARGIN;
    const bottom = y1 * scale + MARGIN;
    if (top < el.scrollTop + 40 || bottom > el.scrollTop + el.clientHeight - 40) {
      const target = Math.max(0, (top + bottom) / 2 - el.clientHeight / 2);
      el.scrollTo({ top: target, behavior: Math.abs(target - el.scrollTop) > 2 * el.clientHeight ? "auto" : "smooth" });
    }
  }, [selected, size.height > 0]); // eslint-disable-line react-hooks/exhaustive-deps

  const onWheel = useCallback(
    (e: React.WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      const next = Math.min(4, Math.max(0.05, scale * (e.deltaY < 0 ? 1.1 : 1 / 1.1)));
      onZoom(next);
    },
    [scale, onZoom],
  );

  const top = (scroll - MARGIN) / scale;
  const bottom = (scroll + size.height - MARGIN) / scale;
  const margin = size.height / scale;
  const visibleList = layout.slices.filter((s) => s.offsetY + s.stripHeight > top - margin && s.offsetY < bottom + margin).map((s) => s.index);
  const visible = new Set(visibleList);
  const key = `${props.revision}:${props.cleanVersion}`;
  const translated = useTranslated(props.path, key, visibleList, views.includes("translated"));

  // The selected text's lettering (where the engine draws it), for its handles.
  const selectedRegion = regions.find((r) => r.id === selected) ?? null;
  const [letter, setLetter] = useState<LetteringBox | null>(null);
  const [bands, setBands] = useState<Band[]>([]);
  const [alt, setAlt] = useState(false);
  useEffect(() => {
    const down = (e: KeyboardEvent) => e.key === "Alt" && setAlt(true);
    const up = (e: KeyboardEvent) => e.key === "Alt" && setAlt(false);
    const blur = () => setAlt(false);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, []);
  const sliceIndex = selectedRegion ? sliceAt(layout, (boxOf(selectedRegion)[1] + boxOf(selectedRegion)[3]) / 2) : -1;
  // A new selection starts without handles; a re-render of the same one keeps the old frame until
  // the new one arrives (a drag in progress must not lose its handles).
  const letterFor = useRef<string | null>(null);
  useEffect(() => {
    if (letterFor.current !== selected) {
      letterFor.current = selected;
      setLetter(null);
    }
    if (!selectedRegion || !views.includes("translated")) return;
    let alive = true;
    post<LetteringState>("/chapters/lettering", { path: props.path, index: sliceIndex })
      .then((r) => alive && setLetter(r.items.find((i) => i.id === selectedRegion.id) ?? null))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [selected, key, views.join()]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    // A band goes once its slice is re-rendered with the saved change.
    if (bands.some((b) => translated[b.index]?.key !== b.key)) {
      setBands((old) =>
        old.filter((b) => {
          const stale = translated[b.index]?.key !== b.key;
          if (stale) URL.revokeObjectURL(b.url);
          return !stale;
        }),
      );
    }
  }, [translated, bands]);

  // While dragging: only the band around the text is re-rendered (one request at a time, the latest wins).
  const inFlight = useRef(false);
  const queued = useRef<Partial<Region> | null>(null);
  const renderBand = useCallback(
    (change: Partial<Region>) => {
      if (!selectedRegion || sliceIndex < 0) return;
      if (inFlight.current) {
        queued.current = change;
        return;
      }
      inFlight.current = true;
      const style = (change.typeset ?? selectedRegion.typeset ?? {}) as Style;
      const [bx0, by0, bx1, by1] = boxOf(selectedRegion);
      // The band must hold both the text as it was (or it shows through, half cut: a ghost) and the
      // text as it will be: grown by a larger size or a wider wrap, moved, turned, or a longer line.
      const centre = letter?.centerY ?? (by0 + by1) / 2;
      const grow = letter
        ? Math.max(1, style.size ? style.size / letter.fontSize : 1, style.width ? style.width / Math.max(1, letter.width) : 1)
        : 1;
      const extent = letter ? Math.max(letter.width, letter.height, letter.fontSize * (letter.lines.length + 1)) : Math.max(by1 - by0, bx1 - bx0);
      const textLength = (change.translation ?? selectedRegion.translation ?? "").length;
      const longer = letter && change.translation !== undefined ? Math.max(1, textLength / Math.max(1, letter.lines.join("").length)) : 1;
      const reach =
        extent * grow * longer * 1.3 + 4 * (letter?.fontSize ?? 40) * grow + 200 + Math.abs(style.offsetY ?? 0) + Math.abs(style.offsetX ?? 0);
      // Every slice the range touches: a text on a seam between two images is drawn on both.
      const top = centre - reach;
      const bottom = centre + reach;
      const touched = layout.slices.filter((x) => x.offsetY < bottom && x.offsetY + x.stripHeight > top);
      // Words typed and not saved yet are part of what is shown.
      const typing = props.liveEdit && !props.liveEdit.cancel && props.liveEdit.id === selectedRegion.id ? props.liveEdit.fields : {};
      const edited = regions.map((r) => (r.id === selectedRegion.id ? { ...r, ...typing, ...change } : r));
      Promise.all(
        touched.map(async (x) => {
          const r0 = Math.max(0, Math.floor((Math.max(top, x.offsetY) - x.offsetY) / x.scale));
          const r1 = Math.min(x.height, Math.ceil((Math.min(bottom, x.offsetY + x.stripHeight) - x.offsetY) / x.scale));
          const blob = await renderSlice(props.path, x.index, { rows: [r0, r1], regions: edited });
          const band: Band = { index: x.index, top: x.offsetY + r0 * x.scale, height: (r1 - r0) * x.scale, url: URL.createObjectURL(blob), key: translated[x.index]?.key ?? key };
          return band;
        }),
      )
        .then((fresh) =>
          setBands((old) => {
            old.forEach((b) => URL.revokeObjectURL(b.url));
            return fresh;
          }),
        )
        .catch(() => undefined)
        .finally(() => {
          inFlight.current = false;
          const next = queued.current;
          queued.current = null;
          if (next) renderBand(next);
        });
    },
    [selectedRegion, letter, sliceIndex, layout, regions, props.path, props.liveEdit, translated, key],
  );
  const live: Live = {
    letter,
    boxMode: alt,
    bands,
    preview: (style) => renderBand({ typeset: style as Region["typeset"] }),
    commit: (style) => {
      renderBand({ typeset: style as Region["typeset"] });
      if (selectedRegion) props.onTypeset(selectedRegion.id, style);
    },
  };

  // Typing a translation: the page follows (a band re-rendered after a short pause); a cancelled edit drops it.
  useEffect(() => {
    const edit = props.liveEdit;
    if (!edit || edit.id !== selected) return;
    if (edit.cancel) {
      setBands((old) => (old.forEach((b) => URL.revokeObjectURL(b.url)), []));
      return;
    }
    const timer = setTimeout(() => renderBand(edit.fields), 200);
    return () => clearTimeout(timer);
  }, [props.liveEdit]); // eslint-disable-line react-hooks/exhaustive-deps

  // The hand tool pans.
  const pan = (e: React.PointerEvent) => {
    if (props.tool !== "hand" || !scroller.current) return;
    const el = scroller.current;
    const x0 = e.clientX;
    const y0 = e.clientY;
    const left = el.scrollLeft;
    const top0 = el.scrollTop;
    const move = (ev: PointerEvent) => {
      el.scrollLeft = left - (ev.clientX - x0);
      el.scrollTop = top0 - (ev.clientY - y0);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const viewName = (v: View) => ({ original: t("原图", "Original"), clean: t("去字", "Cleaned"), translated: t("译图", "Translated") })[v];
  const viewTop = Math.max(0, (scroll - MARGIN) / scale / layout.height);
  const viewH = Math.min(1, size.height / scale / layout.height);

  return (
    <div
      className="canvas"
      onPointerDownCapture={() => {
        // Text being typed in the inspector is saved before anything on the page starts (a drag
        // prevents the field from losing focus by itself, and would show the saved text).
        const active = document.activeElement;
        if (active instanceof HTMLTextAreaElement || active instanceof HTMLInputElement) active.blur();
      }}
    >
      {props.tools}
      <div className={props.tool === "hand" ? "scroller panning" : "scroller"} ref={scroller} onScroll={(e) => {
          setScroll(e.currentTarget.scrollTop);
          rememberCentre();
        }} onWheel={onWheel} onPointerDown={pan}>
        <div className="columns" style={{ padding: MARGIN, gap: GAP }}>
          {views.map((v, i) => (
            <div key={i} className="column">
              {columns > 1 && <div className="colhead">{viewName(v)}</div>}
              <Column props={props} view={v} scale={scale} visible={visible} translated={translated} handles={v === "translated"} live={live} />
            </div>
          ))}
        </div>
      </div>
      <div
        className="minimap"
        onMouseDown={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const f = (e.clientY - rect.top) / rect.height;
          scroller.current?.scrollTo({ top: f * layout.height * scale - size.height / 2 + MARGIN });
        }}
      >
        {regions.map((r) => {
          const [, y0, , y1] = boxOf(r);
          return <i key={r.id} className={r.id === selected ? "sel" : r.review !== "confirmed" ? "pending" : ""} style={{ top: `${(100 * y0) / layout.height}%`, height: `${Math.max(0.4, (100 * (y1 - y0)) / layout.height)}%` }} />;
        })}
        <div className="view" style={{ top: `${viewTop * 100}%`, height: `${viewH * 100}%` }} />
      </div>
      <div className="zoom">
        <button className="btn ghost icon small" onClick={() => onZoom(Math.max(0.05, scale / 1.25))}>
          －
        </button>
        <b style={{ width: 44, textAlign: "center" }}>{Math.round(scale * 100)}%</b>
        <button className="btn ghost icon small" onClick={() => onZoom(Math.min(4, scale * 1.25))}>
          ＋
        </button>
        <button className={zoom === "fit" ? "btn small ghost on" : "btn small ghost"} onClick={() => onZoom("fit")}>
          {t("适合宽度", "Fit width")}
        </button>
        <button className="btn small ghost" onClick={() => onZoom(1)}>
          100%
        </button>
      </div>
      {props.peek && (
        <div className="peek">
          <Icon name="search" size={13} /> {t("框已隐藏，松开空格恢复", "Boxes hidden: release Space")}
        </div>
      )}
    </div>
  );
}
