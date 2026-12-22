// Where the boxes and group frames go: left to right by dependency depth, one horizontal band per
// worker group (so members stay together and frames never overlap) and one for the other tasks. Pure.

export const BOX = { w: 200, h: 72 }; // heading, status and cost lines
export const CHIP = { h: 16, pad: 6 }; // one row per attempt under them, and the room below the trail
export const GAP = { x: 96, y: 24 };
const PAD = 14;
const LABEL = 22;

/** {id: column}, 0 for a task with no prerequisite, else one past its deepest prerequisite. */
function columns(graph) {
  const needs = new Map(graph.nodes.map((n) => [n.id, []]));
  for (const e of graph.edges) if (needs.has(e.from)) needs.get(e.to)?.push(e.from);
  const depth = new Map();
  const visit = (id) => {
    if (!depth.has(id)) {
      depth.set(id, 0); // ends a cycle
      depth.set(id, Math.max(0, ...needs.get(id).map((from) => visit(from) + 1)));
    }
    return depth.get(id);
  };
  graph.nodes.forEach((n) => visit(n.id));
  return depth;
}

/** {boxes: {id: {x, y, w, h}}, groups: [{worker, label, members, x, y, w, h}], bounds: {x, y, w, h}} */
export function layout(graph) {
  const column = columns(graph);
  const heights = new Map(graph.nodes.map((n) =>
    [n.id, BOX.h + (n.chips?.length ? n.chips.length * CHIP.h + CHIP.pad : 0)]));
  const bands = new Map(); // worker (null: no group) -> its tasks, in task order
  for (const n of graph.nodes) {
    if (!bands.has(n.worker)) bands.set(n.worker, []);
    bands.get(n.worker).push(n.id);
  }
  const boxes = {};
  const groups = [];
  let top = 0;
  for (const [worker, ids] of bands) {
    const group = graph.groups.find((g) => g.worker === worker);
    const first = top + PAD + LABEL;
    const next = new Map(); // column -> the y of its next box
    for (const id of ids) {
      const c = column.get(id);
      const y = next.get(c) ?? first;
      const h = heights.get(id);
      next.set(c, y + h + GAP.y);
      boxes[id] = { x: PAD + c * (BOX.w + GAP.x), y, w: BOX.w, h };
    }
    const bottom = Math.max(...next.values()) - GAP.y + PAD;
    if (group) {
      const xs = ids.map((id) => boxes[id].x);
      const x = Math.min(...xs) - PAD;
      groups.push({ ...group, x, y: top, w: Math.max(...xs) + BOX.w + PAD - x, h: bottom - top });
    }
    top = bottom + GAP.y;
  }
  const all = [...Object.values(boxes), ...groups];
  const bounds = {
    x: 0,
    y: 0,
    w: Math.max(0, ...all.map((r) => r.x + r.w)),
    h: Math.max(0, ...all.map((r) => r.y + r.h)),
  };
  return { boxes, groups, bounds };
}

export const MIN_ZOOM = 0.25;
export const MAX_ZOOM = 2;
const MARGIN = 24;

/* A view is {x, y, zoom}: a world point shows at (x + wx * zoom, y + wy * zoom). */

export const clampZoom = (zoom) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom));

/** `view` scaled by `factor`, with the world point under `point` staying there. */
export function zoomAt(view, point, factor) {
  const zoom = clampZoom(view.zoom * factor);
  const k = zoom / view.zoom; // of the clamped zoom, or the point drifts at a limit
  return { x: point.x - (point.x - view.x) * k, y: point.y - (point.y - view.y) * k, zoom };
}

/** The box a step from `id` in a direction ("left", "right", "up", "down"), or null. The nearest one that way,
 *  counting sideways distance double so that a step goes as straight as it can. */
export function neighbour(boxes, id, direction) {
  const middle = (b) => ({ x: b.x + b.w / 2, y: b.y + b.h / 2 });
  const from = middle(boxes[id]);
  const [axis, other] = ["left", "right"].includes(direction) ? ["x", "y"] : ["y", "x"];
  const sign = ["right", "down"].includes(direction) ? 1 : -1;
  let best = null;
  for (const [key, box] of Object.entries(boxes)) {
    const at = middle(box);
    const along = (at[axis] - from[axis]) * sign;
    const cost = along + 2 * Math.abs(at[other] - from[other]);
    if (key !== id && along > 1 && (!best || cost < best.cost)) best = { key, cost };
  }
  return best?.key ?? null;
}

/** `view` moved just enough to show world rectangle `box` in `size`. */
export function reveal(view, box, size) {
  const shift = (at, length, room) => {
    if (at < MARGIN) return MARGIN - at;
    return Math.min(0, room - MARGIN - (at + length));
  };
  const z = view.zoom;
  return {
    ...view,
    x: view.x + shift(view.x + box.x * z, box.w * z, size.width),
    y: view.y + shift(view.y + box.y * z, box.h * z, size.height),
  };
}

/** The view that frames `bounds` in the middle of `size` ({width, height}). */
export function fit(bounds, size) {
  const room = (length) => Math.max(0, length - 2 * MARGIN);
  const ratio = (length, world) => (world > 0 ? room(length) / world : Infinity);
  const zoom = clampZoom(Math.min(ratio(size.width, bounds.w), ratio(size.height, bounds.h)));
  return {
    x: (size.width - bounds.w * zoom) / 2 - bounds.x * zoom,
    y: (size.height - bounds.h * zoom) / 2 - bounds.y * zoom,
    zoom,
  };
}
