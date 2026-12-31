// Map: every node this node knows about, and how they are connected.
// Rows: cloud hubs, this node, paired machines, then machines seen only through a peer.
// Nodes reported only by a peer (one hop away) are drawn dashed.

import { agentClass, agentMark, avatar, every, fill, h, meta, nodes, onLeave, pill, prefs, remoteHref, talkHref } from "../lib.js";

const NS = "http://www.w3.org/2000/svg";
function svg(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) el.setAttribute(k, v);
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}

// Turn the node list into a graph: nodes (known, one-hop, cloud placeholder) and undirected links.
function buildGraph(list) {
  const byName = new Map(list.map((n) => [n.name, { ...n, known: true }]));
  const links = new Map();
  for (const n of list) {
    for (const l of n.links || []) {
      if (!byName.has(l.to)) byName.set(l.to, { name: l.to, known: false, online: null, kind: l.uplink ? "cloud" : "edge" });
      const key = [n.name, l.to].sort().join("\u0000");
      const prev = links.get(key);
      links.set(key, { a: n.name, b: l.to, transport: prev?.uplink || l.uplink ? "uplink" : prev?.transport === "mailbox" ? "mailbox" : l.transport, uplink: !!(prev?.uplink || l.uplink) });
    }
  }
  const all = [...byName.values()];
  if (!all.some((n) => n.kind === "cloud")) all.push({ name: "Cloud hub", placeholder: true, kind: "cloud", online: null });
  return { nodes: all, links: [...links.values()] };
}

// Shorten a text element with "…" until it fits in max pixels (needs the element in the page).
function fit(text, max) {
  const full = text.textContent;
  if (max <= 0 || text.getComputedTextLength() <= max) return;
  let n = full.length;
  while (n > 1 && text.getComputedTextLength() > max) text.textContent = full.slice(0, --n) + "…";
}

// Names, kinds and the second line are measured after drawing, so they never overlap at any width.
function fitLabels(root) {
  for (const g of root.querySelectorAll(".node")) {
    const w = Number(g.dataset.w), name = g.querySelector(".name"), kind = g.querySelector(".kind");
    fit(name, w - 26 - 10 - (kind ? kind.getComputedTextLength() + 8 : 0));
    fit(g.querySelector(".sub"), w - 22);
  }
}

// Four bands: cloud hubs, this node, paired machines, machines seen only through a peer.
// Keeping one-hop machines in their own band means every line runs between bands, so its
// label sits in the gap instead of under a box. Phones get two wide boxes per row.
function layout(graph, width) {
  const gapX = 16, gapY = 60, bh = 92;
  const narrow = width < 560;
  const bw = narrow ? Math.floor((width - gapX) / 2) : 220;
  const perRow = narrow ? 2 : Math.max(1, Math.floor((width + gapX) / (bw + gapX)));
  const rest = graph.nodes.filter((n) => n.kind !== "cloud" && !n.self);
  const bands = [graph.nodes.filter((n) => n.kind === "cloud"), graph.nodes.filter((n) => n.self),
    rest.filter((n) => n.known), rest.filter((n) => !n.known)].filter((b) => b.length);
  const pos = new Map();
  let y = 8;
  for (const band of bands) {
    for (let i = 0; i < band.length; i += perRow) {
      const row = band.slice(i, i + perRow);
      const total = row.length * bw + (row.length - 1) * gapX;
      row.forEach((n, j) => pos.set(n.name, { x: (width - total) / 2 + j * (bw + gapX), y, w: bw, h: bh }));
      y += bh + gapY;
    }
  }
  return { pos, height: y - gapY + 10 };
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function drawMap(list, width, selected, onSelect) {
  const graph = buildGraph(list);
  const { pos, height } = layout(graph, width);
  const center = (p) => [p.x + p.w / 2, p.y + p.h / 2];
  const edges = graph.links.filter((l) => pos.has(l.a) && pos.has(l.b)).map((l) => {
    const [x1, y1] = center(pos.get(l.a)), [x2, y2] = center(pos.get(l.b));
    const live = graph.nodes.find((n) => n.name === l.a)?.online !== false && graph.nodes.find((n) => n.name === l.b)?.online !== false;
    // A straight line that would run through another node's box bends around it instead,
    // so it cannot be mistaken for a connection to that node.
    const crosses = [...pos.entries()].some(([name, p]) => name !== l.a && name !== l.b &&
      [0.2, 0.35, 0.5, 0.65, 0.8].some((t) => {
        const x = x1 + (x2 - x1) * t, y = y1 + (y2 - y1) * t;
        return x > p.x - 6 && x < p.x + p.w + 6 && y > p.y - 6 && y < p.y + p.h + 6;
      }));
    const len = Math.hypot(x2 - x1, y2 - y1) || 1, bend = crosses ? pos.get(l.a).w * 1.5 : 0;  // the curve's middle clears a box by half this
    const cx = (x1 + x2) / 2 + ((y2 - y1) / len) * bend, cy = (y1 + y2) / 2 - ((x2 - x1) / len) * bend;
    const labelX = Math.min(width - 28, Math.max(28, (x1 + x2) / 2 + (cx - (x1 + x2) / 2) / 2)), labelY = (y1 + y2) / 2 + (cy - (y1 + y2) / 2) / 2;
    return svg("g", { class: "edge" + (live ? "" : " down") + (l.transport === "http" ? "" : " dashed") },
      svg("path", { d: `M${x1},${y1} Q${cx},${cy} ${x2},${y2}`, fill: "none" }),
      svg("text", { x: labelX, y: labelY - 4, "text-anchor": "middle" }, l.transport));
  });
  const boxes = graph.nodes.map((n) => {
    const p = pos.get(n.name);
    const state = n.placeholder ? "planned" : n.online === true ? "online" : n.online === false ? "offline" : "unknown";
    const sub = n.placeholder ? "not open yet" : !n.known ? "seen through a peer" : n.online ? `${n.running ? `${n.running}/${n.max_concurrent_tasks} running` : "idle"} · ${plural(n.agents.filter((a) => a.available).length, "agent")}` : "offline";
    const tag = n.self ? "you" : n.kind === "cloud" ? "cloud" : null;  // "edge" is the default and not worth the space
    const g = svg("g", { class: `node ${state}` + (n.name === selected ? " selected" : ""), transform: `translate(${p.x},${p.y})`,
      "data-name": n.name, "data-w": p.w, tabindex: n.placeholder ? null : 0, role: n.placeholder ? null : "button",
      "aria-pressed": n.placeholder ? null : String(n.name === selected), "aria-label": `${n.name}, ${n.self ? "this node, " : ""}${state}` },
      svg("rect", { width: p.w, height: p.h, rx: 14 }),
      svg("circle", { cx: 16, cy: 20, r: 4.5, class: "dot" }),
      svg("text", { x: 26, y: 25, class: "name" }, n.name),
      tag && svg("text", { x: p.w - 10, y: 24, "text-anchor": "end", class: "kind" }, tag),
      svg("text", { x: 12, y: 44, class: "sub" }, sub),
      (n.agents || []).filter((a) => a.available).slice(0, 5).map((a, i) => svg("g", { class: "mark " + agentClass(a.name), transform: `translate(${24 + i * 30},68)` },
        svg("circle", { r: 12 }), svg("text", { y: 3.5, "text-anchor": "middle" }, agentMark(a.name)))));
    if (!n.placeholder) {
      g.addEventListener("click", () => onSelect(n.name));
      g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(n.name); } });
    }
    return g;
  });
  return { el: svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, class: "fleetmap", role: "group", "aria-label": "Map of fleet nodes and their connections" }, edges, boxes), graph };
}

function details(n, graph) {
  if (!n) return h("p", { class: "muted small" }, "Select a node to see what it runs and how it is connected.");
  const linked = graph.links.filter((l) => l.a === n.name || l.b === n.name).map((l) => `${l.a === n.name ? l.b : l.a} (${l.transport})`);
  if (!n.known) {
    return h("div", { class: "card" }, h("div", { class: "row" }, h("span", { class: "title" }, n.name), h("span", { class: "pill" }, "one hop away")),
      h("p", { class: "muted small", style: "margin:6px 0 0" }, `This node is not paired with ${n.name}; it is known because a peer is connected to it: ${linked.join(", ")}.`));
  }
  return h("div", { class: "card" },
    h("div", { class: "row" }, h("span", { class: "title" }, n.name, n.self ? h("span", { class: "muted small" }, "  (this node)") : null),
      h("span", {}, h("span", { class: "pill kind" }, n.kind), " ", pill(n.online ? "online" : "offline"))),
    n.online ? [
      meta(`${n.platform} · ${n.hostname}`, `${n.running}/${n.max_concurrent_tasks} running`, `${n.queued} queued`, n.pending_approval ? `${n.pending_approval} awaiting approval` : null),
      h("div", { class: "chips" }, n.agents.map((a) => h("span", { class: "agent-tag" + (a.available ? "" : " off") }, avatar(a.name), a.name + (a.available ? "" : " (missing)"))),
        n.labels.filter((l) => l !== n.kind).map((l) => h("span", { class: "chip label" }, "#" + l))),
      meta("Connected to: " + (linked.join(", ") || "nothing yet")),
      h("div", { class: "actions" },
        h("button", { onclick: () => { prefs.set("w.node", n.name); location.hash = "#/work"; } }, "Show its work"),
        talkHref(n) ? h("a", { class: "btn", href: talkHref(n) }, "New conversation") : null,
        remoteHref(n) ? h("a", { class: "btn", href: remoteHref(n) }, "Control this PC") : null),
    ] : meta(n.error || "unreachable"));
}

export async function view(render) {
  const box = h("div", { class: "mapbox" }), panel = h("div");
  let list = [], selected = null, lastWidth = 0, graph = null;
  // Selecting a node only restyles the drawing, so keyboard focus stays on that node.
  const select = (name) => {
    selected = name;
    for (const g of box.querySelectorAll(".node[role=button]")) {
      const on = g.dataset.name === name;
      g.classList.toggle("selected", on); g.setAttribute("aria-pressed", String(on));
    }
    fill(panel, details(graph.nodes.find((n) => n.name === selected), graph));
  };
  const paint = () => {
    const focused = box.contains(document.activeElement) ? document.activeElement.dataset?.name : null;
    lastWidth = Math.max(300, box.clientWidth || 360);
    const drawn = drawMap(list, lastWidth, selected, select);
    graph = drawn.graph;
    fill(box, drawn.el);
    fitLabels(drawn.el);
    fill(panel, details(graph.nodes.find((n) => n.name === selected), graph));
    // A refresh replaces the drawing; put focus back on the node that had it.
    if (focused != null) [...box.querySelectorAll(".node[tabindex]")].find((g) => g.dataset.name === focused)?.focus({ preventScroll: true });
  };
  const draw = async () => {
    list = await nodes(true);
    selected ??= list.find((n) => n.self)?.name ?? null;  // start with this machine instead of an empty panel
    paint();
  };
  render(h("h1", {}, "Map"),
    h("p", { class: "muted small" }, "Every node this one knows about. Solid lines are direct connections; dashed lines go through a hub or a reverse link."),
    h("div", { class: "mapgrid" }, h("div", { class: "mapcard" }, box,
    h("div", { class: "maplegend small muted" }, h("span", { class: "lg online" }, "online"), h("span", { class: "lg offline" }, "offline"),
      h("span", { class: "lg unknown" }, "seen through a peer"), h("span", { class: "lg planned" }, "not set up"))),
    panel));
  await draw();
  const resize = new ResizeObserver(() => { if (Math.abs((box.clientWidth || 0) - lastWidth) > 24) paint(); });
  resize.observe(box);
  onLeave(() => resize.disconnect());
  every(10000, draw);
}
