// Direct manipulation on the page.
//  - TextLayer (译图): the selected text as a layer. Drag inside to move it, a corner to scale it (its
//    line breaks stay), a side to re-wrap it at its size (竖排: the top or bottom, the columns' length), the knob above to turn it (⇧ snaps to 15°,
//    double-click: level). The page re-renders as you drag; the release is one undoable edit.
//  - BoxEditor (原图/去字, review): move, resize, turn or distort the region's box.
//  - BoxDrawer: draw a new box.
import { keys } from "../api";
import { useRef, useState, type PointerEvent as RPointerEvent } from "react";
import type { LetteringBox } from "../contract/lettering_state";
import { useT } from "../i18n";
import type { Box, Region, Style } from "./chapter";
import { angleOf, bounds, centre, corners, isUpright, matrix3d, moved, quadOf, rotated, rounded, sizeOf, type Point, type Quad } from "./quad";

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
  // In a turned box the text is set in the box's own frame: screen moves and angles turned back.
  const frame = base.frameAngle ?? 0;
  if (g.kind === "move") {
    const [dx, dy] = rotate(g.dx / scale, g.dy / scale, -frame);
    next.offsetX = Math.round((origin.offsetX ?? 0) + dx);
    next.offsetY = Math.round((origin.offsetY ?? 0) + dy);
  } else if (g.kind === "scale") {
    next.size = Math.max(4, Math.round(base.fontSize * g.f));
    if (!next.lines && base.lines.length) next.lines = base.lines; // scaling must not re-wrap
    next.width = null;
  } else if (g.kind === "stretch") {
    next.size = Math.round(base.fontSize);
    next.lines = null;
    next.width = Math.round(Math.max(base.fontSize, (base.vertical ? base.height : base.width) + g.d / scale));
  } else {
    next.rotation = Math.round((((g.deg - frame + 540) % 360) - 180) * 10) / 10;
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
    if (b.vertical) h = Math.max(b.fontSize * scale + 2 * PAD, h + live.d);
    else w = Math.max(b.fontSize * scale + 2 * PAD, w + live.d);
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
      const [ax, ay] = rotate(x - anchor.current!.x, y - anchor.current!.y, -b.rotation);
      return { kind: "stretch", d: 2 * side * (b.vertical ? ay : ax) };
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
        // 竖排: the columns' length is set at the top and bottom.
        const p = b.vertical ? at(0, (side * h) / 2) : at((side * w) / 2, 0);
        const turn = b.vertical ? deg + 90 : deg;
        return <i key={side} className="tl-side" style={{ left: p.left, top: p.top, transform: `translate(-50%, -50%) rotate(${turn}deg)`, cursor: b.vertical ? "ns-resize" : undefined }} onPointerDown={onSide(side)} />;
      })}
      <i className="tl-knob" style={{ left: knob.left, top: knob.top }} onPointerDown={onKnob} onDoubleClick={() => onCommit({ ...style, rotation: 0 })} title={keys("⇧ 15° · ⌥")} />
      {live && (
        <span className="tl-readout" style={{ left: cx, top: cy + h / 2 + 10 }}>
          {live.kind === "rotate" ? `${deg.toFixed(1)}°` : live.kind === "scale" ? `${Math.round(b.fontSize * live.f)} px` : live.kind === "stretch" ? `${Math.round(Math.max(b.fontSize, (b.vertical ? b.height : b.width) + live.d / scale))} px` : `${Math.round(live.dx / scale)}, ${Math.round(live.dy / scale)}`}
        </span>
      )}
    </div>
  );
}

// -- region boxes ---------------------------------------------------------------------------------

const MIN = 8; // strip px

type Edges = { l?: boolean; r?: boolean; t?: boolean; b?: boolean };

/** The region's box: drag inside to move it; the handles resize it, ⌘ on a corner pulls that corner
 *  alone (distorts it), the knob above turns it (⇧ snaps to 15°, double-click: upright again). A
 *  turned or distorted box: its corners move freely, its sides move along their normal. */
export function BoxEditor({
  region,
  box,
  scale,
  stripEl,
  onCommit,
  onShape,
  edges,
}: {
  region: Region;
  box: Box;
  scale: number;
  stripEl: () => HTMLElement | null;
  onCommit: (b: Box) => void;
  /** A turned or distorted box (null: back to the upright `box`). */
  onShape: (q: Quad | null, box: Box) => void;
  /** Over the lettered text (译图): moved by its outline only, its inside moves the text. */
  edges?: boolean;
}) {
  const t = useT();
  const [live, setLive] = useState<Quad | null>(null);
  const [readout, setReadout] = useState<string | null>(null);
  const shaped = !!region.quad;
  const q0 = quadOf(region, box);
  const q = live ?? q0;

  const finish = (next: Quad, asQuad: boolean) => {
    if (!asQuad || isUpright(next)) {
      const b = bounds(next).map(Math.round) as Box;
      if (shaped) onShape(null, b);
      else onCommit(b);
    } else onShape(rounded(next), bounds(next));
  };

  const drag = (e: RPointerEvent, make: (dx: number, dy: number, ev: PointerEvent, at: Point) => Quad, asQuad: boolean) => {
    e.stopPropagation();
    e.preventDefault();
    const rect = stripEl()!.getBoundingClientRect();
    const x0 = e.clientX;
    const y0 = e.clientY;
    let last: Quad | null = null;
    const move = (ev: PointerEvent) => {
      last = make((ev.clientX - x0) / scale, (ev.clientY - y0) / scale, ev, [(ev.clientX - rect.left) / scale, (ev.clientY - rect.top) / scale]);
      setLive(last);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      if (last) finish(last, asQuad);
      setLive(null);
      setReadout(null);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const onMove = (e: RPointerEvent) => drag(e, (dx, dy) => moved(q0, dx, dy), shaped);
  // An upright box resizes by its edges, as before.
  const onResize = (edges: Edges) => (e: RPointerEvent) =>
    drag(
      e,
      (dx, dy) => {
        let [a, c, d, f] = box;
        if (edges.l) a = Math.min(d - MIN, a + dx);
        if (edges.r) d = Math.max(a + MIN, d + dx);
        if (edges.t) c = Math.min(f - MIN, c + dy);
        if (edges.b) f = Math.max(c + MIN, f + dy);
        return corners([a, c, d, f]);
      },
      false,
    );
  const onCorner = (i: number) => (e: RPointerEvent) =>
    drag(e, (dx, dy) => q0.map((p, j) => (j === i ? [p[0] + dx, p[1] + dy] : p)) as Quad, true);
  // A side of a turned box moves along its normal (the box stays a turned rectangle).
  const onSide = (i: number) => (e: RPointerEvent) => {
    const a = q0[i];
    const b = q0[(i + 1) % 4];
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    const nx = (b[1] - a[1]) / len;
    const ny = -(b[0] - a[0]) / len;
    drag(
      e,
      (dx, dy) => {
        const t = dx * nx + dy * ny;
        return q0.map((p, j) => (j === i || j === (i + 1) % 4 ? [p[0] + nx * t, p[1] + ny * t] : p)) as Quad;
      },
      true,
    );
  };
  const onKnob = (e: RPointerEvent) => {
    const [cx, cy] = centre(q0);
    const rect = stripEl()!.getBoundingClientRect();
    const from = Math.atan2((e.clientY - rect.top) / scale - cy, (e.clientX - rect.left) / scale - cx);
    const base = angleOf(q0);
    drag(
      e,
      (_dx, _dy, ev, [x, y]) => {
        let deg = base + ((Math.atan2(y - cy, x - cx) - from) * 180) / Math.PI;
        deg = ((deg + 540) % 360) - 180;
        if (ev.shiftKey) deg = Math.round(deg / 15) * 15;
        setReadout(`${deg.toFixed(1)}°`);
        return rotated(q0, deg - base, [cx, cy]);
      },
      true,
    );
  };

  const s = q.map(([x, y]) => [x * scale, y * scale]) as Quad;
  const [w, h] = sizeOf(s);
  const mid = (i: number): Point => [(s[i][0] + s[(i + 1) % 4][0]) / 2, (s[i][1] + s[(i + 1) % 4][1]) / 2];
  // The knob: out from the top side's middle, along its outward normal.
  const top = mid(0);
  const tl = Math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1]) || 1;
  const knob: Point = [top[0] + ((s[1][1] - s[0][1]) / tl) * KNOB, top[1] - ((s[1][0] - s[0][0]) / tl) * KNOB];
  const upright = !shaped && !live;
  const [x0, y0, x1, y1] = box.map((v) => v * scale);
  const resize: [string, Edges, number, number][] = [
    ["ns-resize", { t: true }, (x0 + x1) / 2, y0],
    ["ew-resize", { r: true }, x1, (y0 + y1) / 2],
    ["ns-resize", { b: true }, (x0 + x1) / 2, y1],
    ["ew-resize", { l: true }, x0, (y0 + y1) / 2],
  ];
  const cornerEdges: Edges[] = [{ l: true, t: true }, { r: true, t: true }, { r: true, b: true }, { l: true, b: true }];
  return (
    <div className="box-editor">
      {/* An upright box is placed plainly: WebKit (the app's web view) missed pointer presses on the
          matrix3d frame under the text box's editor layer, so the bubble could not be dragged there. */}
      <div
        className={`be-frame k-${region.kind}`}
        style={{
          ...(upright
            ? { left: x0, top: y0, width: x1 - x0, height: y1 - y0 }
            : { left: 0, top: 0, width: w, height: h, transformOrigin: "0 0", transform: matrix3d(w, h, s) }),
          ...(edges ? { pointerEvents: "none" as const } : {}),
        }}
        onPointerDown={onMove}
      />
      {edges &&
        upright &&
        (
          [
            [x0 - 5, y0 - 5, x1 - x0 + 10, 10],
            [x0 - 5, y1 - 5, x1 - x0 + 10, 10],
            [x0 - 5, y0 - 5, 10, y1 - y0 + 10],
            [x1 - 5, y0 - 5, 10, y1 - y0 + 10],
          ] as const
        ).map(([left, top, width, height], i) => <i key={`m${i}`} className="tb-edge" style={{ left, top, width, height }} title={t("拖动移动框", "Drag to move the box")} onPointerDown={onMove} />)}
      {!edges && (
        <svg className="tl-stem">
          <line x1={top[0]} y1={top[1]} x2={knob[0]} y2={knob[1]} />
        </svg>
      )}
      {s.map(([x, y], i) => (
        <i
          key={`c${i}`}
          className={shaped ? "be-handle free" : "be-handle"}
          style={{ left: x, top: y, cursor: shaped ? "crosshair" : i % 2 === 0 ? "nwse-resize" : "nesw-resize" }}
          onPointerDown={(e) => (shaped || e.metaKey || e.ctrlKey ? onCorner(i)(e) : onResize(cornerEdges[i])(e))}
          title={shaped ? t("拖动这个角（变形）", "Drag this corner (distort)") : keys(t("⌘ 拖动：只移这个角（变形）", "⌘-drag: this corner alone (distort)"))}
        />
      ))}
      {upright
        ? resize.map(([cursor, edges, x, y], i) => <i key={`s${i}`} className="be-handle" style={{ left: x, top: y, cursor }} onPointerDown={onResize(edges)} />)
        : [0, 1, 2, 3].map((i) => {
            const [x, y] = mid(i);
            return <i key={`s${i}`} className="be-handle" style={{ left: x, top: y, cursor: "move" }} onPointerDown={onSide(i)} />;
          })}
      {!edges && <i className="tl-knob" style={{ left: knob[0], top: knob[1] }} onPointerDown={onKnob} onDoubleClick={() => shaped && onShape(null, box)} title={keys(t("拖动旋转 · ⇧ 15° · 双击摆正", "Drag to turn · ⇧ 15° · double-click: upright"))} />}
      {readout && (
        <span className="tl-readout" style={{ left: centre(s)[0], top: Math.max(...s.map((p) => p[1])) + 10 }}>
          {readout}
        </span>
      )}
    </div>
  );
}

/** A bubble's text box (the dashed outline: what is erased), moved by its outline and resized by
 * its handles; inside it, a drag still moves the bubble. */
export function TextBoxEditor({ box, bubble, scale, onCommit }: { box: Box; bubble?: Box | null; scale: number; onCommit: (b: Box) => void }) {
  const t = useT();
  const [live, setLive] = useState<Box | null>(null);
  const drag = (e: RPointerEvent, edges: Edges | null) => {
    e.stopPropagation();
    e.preventDefault();
    const x0 = e.clientX;
    const y0 = e.clientY;
    let last: Box | null = null;
    const move = (ev: PointerEvent) => {
      const dx = (ev.clientX - x0) / scale;
      const dy = (ev.clientY - y0) / scale;
      let [a, c, d, f] = box;
      if (!edges) [a, c, d, f] = [a + dx, c + dy, d + dx, f + dy];
      else {
        if (edges.l) a = Math.min(d - MIN, a + dx);
        if (edges.r) d = Math.max(a + MIN, d + dx);
        if (edges.t) c = Math.min(f - MIN, c + dy);
        if (edges.b) f = Math.max(c + MIN, f + dy);
      }
      last = [a, c, d, f];
      setLive(last);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      if (last) onCommit(last.map(Math.round) as Box);
      setLive(null);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const [x0, y0, x1, y1] = (live ?? box).map((v) => v * scale);
  const mx = (x0 + x1) / 2;
  const my = (y0 + y1) / 2;
  const handles: [string, Edges, number, number][] = [
    ["nwse-resize", { l: true, t: true }, x0, y0],
    ["ns-resize", { t: true }, mx, y0],
    ["nesw-resize", { r: true, t: true }, x1, y0],
    ["ew-resize", { r: true }, x1, my],
    ["nwse-resize", { r: true, b: true }, x1, y1],
    ["ns-resize", { b: true }, mx, y1],
    ["nesw-resize", { l: true, b: true }, x0, y1],
    ["ew-resize", { l: true }, x0, my],
  ];
  const tip = t("去字范围：拖虚线移动，拖小方块改大小", "What is erased: drag the dashed line to move it, the squares to resize");
  return (
    <div className="box-editor">
      <div className="tb-frame" style={{ left: x0, top: y0, width: x1 - x0, height: y1 - y0 }} />
      {/* Grabbed along its dashed line only (four thin strips): inside it, a drag moves the bubble. */}
      {/* A strip right on the bubble's own edge would cover the bubble's handles: left out. */}
      {(
        [
          [x0 - 5, y0 - 5, x1 - x0 + 10, 10, 1],
          [x0 - 5, y1 - 5, x1 - x0 + 10, 10, 3],
          [x0 - 5, y0 - 5, 10, y1 - y0 + 10, 0],
          [x1 - 5, y0 - 5, 10, y1 - y0 + 10, 2],
        ] as const
      )
        .filter(([, , , , side]) => !bubble || Math.abs([x0, y0, x1, y1][side] - bubble[side] * scale) > 10)
        .map(([left, top, width, height], i) => (
        <i key={`e${i}`} className="tb-edge" style={{ left, top, width, height }} title={tip} onPointerDown={(e) => drag(e, null)} />
      ))}
      {handles.map(([cursor, edges, x, y], i) => (
        <i key={i} className="tb-handle" style={{ left: x, top: y, cursor }} title={tip} onPointerDown={(e) => drag(e, edges)} />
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
