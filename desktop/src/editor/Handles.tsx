// Direct manipulation on the page.
//  - TextLayer (译图): the selected text as a layer. Drag inside to move it, a corner to scale it (its
//    line breaks stay), a side to re-wrap it at its size, the knob above to turn it (⇧ snaps to 15°,
//    double-click: level). The page re-renders as you drag; the release is one undoable edit.
//  - BoxEditor (原图/去字, review): move or resize the region's box.
//  - BoxDrawer: draw a new box.
import { useRef, useState, type PointerEvent as RPointerEvent } from "react";
import type { LetteringBox } from "../contract/lettering_state";
import type { Box, Region, Style } from "./chapter";

const PAD = 6; // screen px around the text block
const KNOB = 26; // knob distance above the block

type Gesture =
  | { kind: "move"; dx: number; dy: number }
  | { kind: "scale"; f: number }
  | { kind: "stretch"; d: number }
  | { kind: "rotate"; deg: number };

function rotate(x: number, y: number, deg: number): [number, number] {
  const a = (deg * Math.PI) / 180;
  return [x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)];
}

/** The style a gesture leads to (strip pixels; mirrors the Mac app's rules). */
export function styled(origin: Style, base: LetteringBox, g: Gesture, scale: number): Style {
  const next: Style = { ...origin };
  if (g.kind === "move") {
    next.offsetX = Math.round((origin.offsetX ?? 0) + g.dx / scale);
    next.offsetY = Math.round((origin.offsetY ?? 0) + g.dy / scale);
  } else if (g.kind === "scale") {
    next.size = Math.max(4, Math.round(base.fontSize * g.f));
    if (!next.lines && base.lines.length) next.lines = base.lines; // scaling must not re-wrap
    next.width = null;
  } else if (g.kind === "stretch") {
    next.size = Math.round(base.fontSize);
    next.lines = null;
    next.width = Math.round(Math.max(base.fontSize, base.width + g.d / scale));
  } else {
    next.rotation = Math.round(g.deg * 10) / 10;
  }
  for (const k of Object.keys(next) as (keyof Style)[]) if (next[k] === null || next[k] === undefined) delete next[k];
  return next;
}

export function TextLayer({
  base,
  style,
  scale,
  stripEl,
  onPreview,
  onCommit,
}: {
  base: LetteringBox;
  style: Style;
  scale: number;
  stripEl: () => HTMLElement | null;
  onPreview: (s: Style) => void;
  onCommit: (s: Style) => void;
}) {
  const [live, setLive] = useState<Gesture | null>(null);
  const anchor = useRef<{ base: LetteringBox; style: Style; x: number; y: number } | null>(null);
  const b = anchor.current?.base ?? base;
  const cx0 = b.centerX * scale;
  const cy0 = b.centerY * scale;
  let cx = cx0;
  let cy = cy0;
  let w = Math.max(b.width, b.fontSize) * scale + 2 * PAD;
  let h = Math.max(b.height, b.fontSize) * scale + 2 * PAD;
  let deg = b.rotation;
  if (live?.kind === "move") {
    cx += live.dx;
    cy += live.dy;
  } else if (live?.kind === "scale") {
    w = (w - 2 * PAD) * live.f + 2 * PAD;
    h = (h - 2 * PAD) * live.f + 2 * PAD;
  } else if (live?.kind === "stretch") {
    w = Math.max(b.fontSize * scale + 2 * PAD, w + live.d);
  } else if (live?.kind === "rotate") deg = live.deg;

  const point = (e: { clientX: number; clientY: number }): [number, number] => {
    const rect = stripEl()!.getBoundingClientRect();
    return [e.clientX - rect.left, e.clientY - rect.top];
  };

  const start = (e: RPointerEvent, make: (x: number, y: number, ev: PointerEvent) => Gesture) => {
    e.stopPropagation();
    e.preventDefault();
    const [x0, y0] = point(e);
    anchor.current = { base, style, x: x0, y: y0 };
    let last: Gesture | null = null;
    let frame = 0;
    const moveHandler = (ev: PointerEvent) => {
      const [x, y] = point(ev);
      last = make(x, y, ev);
      setLive(last);
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => last && onPreview(styled(anchor.current!.style, anchor.current!.base, last, scale)));
    };
    const up = () => {
      window.removeEventListener("pointermove", moveHandler);
      window.removeEventListener("pointerup", up);
      cancelAnimationFrame(frame);
      if (last) onCommit(styled(anchor.current!.style, anchor.current!.base, last, scale));
      anchor.current = null;
      setLive(null);
    };
    window.addEventListener("pointermove", moveHandler);
    window.addEventListener("pointerup", up);
  };

  const onMove = (e: RPointerEvent) => start(e, (x, y) => ({ kind: "move", dx: x - anchor.current!.x, dy: y - anchor.current!.y }));
  const onCorner = (e: RPointerEvent) =>
    start(e, (x, y) => {
      const d0 = Math.hypot(anchor.current!.x - cx0, anchor.current!.y - cy0) || 1;
      return { kind: "scale", f: Math.max(0.1, Math.hypot(x - cx0, y - cy0) / d0) };
    });
  const onSide = (side: 1 | -1) => (e: RPointerEvent) =>
    start(e, (x, y) => {
      const [ax] = rotate(x - anchor.current!.x, y - anchor.current!.y, -b.rotation);
      return { kind: "stretch", d: 2 * side * ax };
    });
  const onKnob = (e: RPointerEvent) =>
    start(e, (x, y, ev) => {
      let a = (Math.atan2(y - cy0, x - cx0) * 180) / Math.PI + 90;
      if (a > 180) a -= 360;
      if (ev.shiftKey) a = Math.round(a / 15) * 15;
      return { kind: "rotate", deg: Math.round(a * 10) / 10 };
    });

  const at = (x: number, y: number) => {
    const [rx, ry] = rotate(x, y, deg);
    return { left: cx + rx, top: cy + ry };
  };
  const corners: [number, number][] = [
    [-w / 2, -h / 2],
    [w / 2, -h / 2],
    [-w / 2, h / 2],
    [w / 2, h / 2],
  ];
  const knob = at(0, -h / 2 - KNOB);
  const stemTop = at(0, -h / 2 - KNOB);
  const stemBottom = at(0, -h / 2);
  return (
    <div className="text-layer">
      <div className="tl-frame" style={{ left: cx - w / 2, top: cy - h / 2, width: w, height: h, transform: `rotate(${deg}deg)` }} onPointerDown={onMove} />
      <svg className="tl-stem">
        <line x1={stemBottom.left} y1={stemBottom.top} x2={stemTop.left} y2={stemTop.top} />
      </svg>
      {corners.map(([x, y], i) => {
        const p = at(x, y);
        return <i key={i} className="tl-corner" style={{ left: p.left, top: p.top, cursor: i === 0 || i === 3 ? "nwse-resize" : "nesw-resize" }} onPointerDown={onCorner} />;
      })}
      {([-1, 1] as const).map((side) => {
        const p = at((side * w) / 2, 0);
        return <i key={side} className="tl-side" style={{ left: p.left, top: p.top, transform: `translate(-50%, -50%) rotate(${deg}deg)` }} onPointerDown={onSide(side)} />;
      })}
      <i className="tl-knob" style={{ left: knob.left, top: knob.top }} onPointerDown={onKnob} onDoubleClick={() => onCommit({ ...style, rotation: 0 })} title="⇧ 15° · ⌥" />
      {live && (
        <span className="tl-readout" style={{ left: cx, top: cy + h / 2 + 10 }}>
          {live.kind === "rotate" ? `${deg.toFixed(1)}°` : live.kind === "scale" ? `${Math.round(b.fontSize * live.f)} px` : live.kind === "stretch" ? `${Math.round(Math.max(b.fontSize, b.width + live.d / scale))} px` : `${Math.round(live.dx / scale)}, ${Math.round(live.dy / scale)}`}
        </span>
      )}
    </div>
  );
}

// -- region boxes ---------------------------------------------------------------------------------

const MIN = 8; // strip px

export function BoxEditor({ region, box, scale, stripEl, onCommit }: { region: Region; box: Box; scale: number; stripEl: () => HTMLElement | null; onCommit: (b: Box) => void }) {
  const [live, setLive] = useState<Box | null>(null);
  const b = live ?? box;
  const start = (e: RPointerEvent, edges: { l?: boolean; r?: boolean; t?: boolean; b?: boolean; move?: boolean }) => {
    e.stopPropagation();
    e.preventDefault();
    const rect = stripEl()!.getBoundingClientRect();
    const x0 = e.clientX;
    const y0 = e.clientY;
    let last: Box | null = null;
    const move = (ev: PointerEvent) => {
      const dx = (ev.clientX - x0) / scale;
      const dy = (ev.clientY - y0) / scale;
      let [a, c, d, f] = box;
      if (edges.move) {
        a += dx;
        d += dx;
        c += dy;
        f += dy;
      } else {
        if (edges.l) a = Math.min(d - MIN, a + dx);
        if (edges.r) d = Math.max(a + MIN, d + dx);
        if (edges.t) c = Math.min(f - MIN, c + dy);
        if (edges.b) f = Math.max(c + MIN, f + dy);
      }
      last = [Math.round(a), Math.round(c), Math.round(d), Math.round(f)];
      setLive(last);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      if (last) onCommit(last);
      setLive(null);
    };
    void rect;
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const [x0, y0, x1, y1] = b.map((v) => v * scale);
  const handles: [string, { l?: boolean; r?: boolean; t?: boolean; b?: boolean }, number, number][] = [
    ["nwse-resize", { l: true, t: true }, x0, y0],
    ["ns-resize", { t: true }, (x0 + x1) / 2, y0],
    ["nesw-resize", { r: true, t: true }, x1, y0],
    ["ew-resize", { r: true }, x1, (y0 + y1) / 2],
    ["nwse-resize", { r: true, b: true }, x1, y1],
    ["ns-resize", { b: true }, (x0 + x1) / 2, y1],
    ["nesw-resize", { l: true, b: true }, x0, y1],
    ["ew-resize", { l: true }, x0, (y0 + y1) / 2],
  ];
  return (
    <div className="box-editor">
      <div className={`be-frame k-${region.kind}`} style={{ left: x0, top: y0, width: x1 - x0, height: y1 - y0 }} onPointerDown={(e) => start(e, { move: true })} />
      {handles.map(([cursor, edges, x, y], i) => (
        <i key={i} className="be-handle" style={{ left: x, top: y, cursor }} onPointerDown={(e) => start(e, edges)} />
      ))}
    </div>
  );
}

export function BoxDrawer({ scale, stripEl, onDraw }: { scale: number; stripEl: () => HTMLElement | null; onDraw: (b: Box) => void }) {
  const [live, setLive] = useState<Box | null>(null);
  const down = (e: RPointerEvent) => {
    e.stopPropagation();
    e.preventDefault();
    const rect = stripEl()!.getBoundingClientRect();
    const sx = (e.clientX - rect.left) / scale;
    const sy = (e.clientY - rect.top) / scale;
    let last: Box | null = null;
    const move = (ev: PointerEvent) => {
      const x = (ev.clientX - rect.left) / scale;
      const y = (ev.clientY - rect.top) / scale;
      last = [Math.round(Math.min(sx, x)), Math.round(Math.min(sy, y)), Math.round(Math.max(sx, x)), Math.round(Math.max(sy, y))];
      setLive(last);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      if (last && last[2] - last[0] >= MIN && last[3] - last[1] >= MIN) onDraw(last);
      setLive(null);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  return (
    <div className="box-drawer" onPointerDown={down}>
      {live && <div className="bd-live" style={{ left: live[0] * scale, top: live[1] * scale, width: (live[2] - live[0]) * scale, height: (live[3] - live[1]) * scale }} />}
    </div>
  );
}
