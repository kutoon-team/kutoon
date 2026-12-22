// A region's box turned or distorted (`Region.quad`): its corners top-left, top-right,
// bottom-right, bottom-left in strip pixels. The engine keeps the region's box the quad's bounds.
import type { Box, Region } from "./chapter";

export type Point = [number, number];
export type Quad = [Point, Point, Point, Point];

export const corners = ([x0, y0, x1, y1]: Box): Quad => [
  [x0, y0],
  [x1, y0],
  [x1, y1],
  [x0, y1],
];

/** The region's outline: its quad, or its upright box. */
export function quadOf(r: Region, box: Box): Quad {
  return (r.quad as Quad | null) ?? corners(box);
}

export function bounds(q: Quad): Box {
  const xs = q.map((p) => p[0]);
  const ys = q.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

export const centre = (q: Quad): Point => [(q[0][0] + q[1][0] + q[2][0] + q[3][0]) / 4, (q[0][1] + q[1][1] + q[2][1] + q[3][1]) / 4];

/** Degrees (clockwise) the quad's top and bottom run at. */
export function angleOf(q: Quad): number {
  const dx = q[1][0] - q[0][0] + (q[2][0] - q[3][0]);
  const dy = q[1][1] - q[0][1] + (q[2][1] - q[3][1]);
  return (Math.atan2(dy, dx) * 180) / Math.PI;
}

/** Width and height of the upright rectangle the quad straightens to. */
export function sizeOf(q: Quad): [number, number] {
  const d = (a: Point, b: Point) => Math.hypot(b[0] - a[0], b[1] - a[1]);
  return [Math.max(1, (d(q[0], q[1]) + d(q[3], q[2])) / 2), Math.max(1, (d(q[0], q[3]) + d(q[1], q[2])) / 2)];
}

export function rotated(q: Quad, deg: number, about: Point = centre(q)): Quad {
  const a = (deg * Math.PI) / 180;
  const c = Math.cos(a);
  const s = Math.sin(a);
  return q.map(([x, y]) => {
    const dx = x - about[0];
    const dy = y - about[1];
    return [about[0] + dx * c - dy * s, about[1] + dx * s + dy * c];
  }) as Quad;
}

export const moved = (q: Quad, dx: number, dy: number): Quad => q.map(([x, y]) => [x + dx, y + dy]) as Quad;

export const rounded = (q: Quad): Quad => q.map(([x, y]) => [Math.round(x * 10) / 10, Math.round(y * 10) / 10]) as Quad;

/** An upright quad: nothing turned or distorted. */
export function isUpright(q: Quad): boolean {
  const [x0, y0, x1, y1] = bounds(q);
  const near = (a: number, b: number) => Math.abs(a - b) < 0.5;
  return near(q[0][0], x0) && near(q[0][1], y0) && near(q[1][0], x1) && near(q[1][1], y0) && near(q[2][0], x1) && near(q[2][1], y1) && near(q[3][0], x0) && near(q[3][1], y1);
}

/** CSS `matrix3d` taking a w×h element (transform-origin 0 0) onto the quad (screen px). */
export function matrix3d(w: number, h: number, q: Quad): string {
  // Unit square -> quad (Heckbert), after scaling the element down to the unit square.
  const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = q;
  const dx1 = x1 - x2;
  const dx2 = x3 - x2;
  const dy1 = y1 - y2;
  const dy2 = y3 - y2;
  const sx = x0 - x1 + x2 - x3;
  const sy = y0 - y1 + y2 - y3;
  const den = dx1 * dy2 - dx2 * dy1 || 1e-9;
  const g = (sx * dy2 - dx2 * sy) / den;
  const hh = (dx1 * sy - sx * dy1) / den;
  const a = x1 - x0 + g * x1;
  const b = x3 - x0 + hh * x3;
  const d = y1 - y0 + g * y1;
  const e = y3 - y0 + hh * y3;
  // Column-major; x and y divided by the element's size first.
  const m = [a / w, d / w, 0, g / w, b / h, e / h, 0, hh / h, 0, 0, 1, 0, x0, y0, 0, 1];
  return `matrix3d(${m.map((v) => +v.toFixed(8)).join(",")})`;
}
