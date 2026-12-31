// Shared building blocks for every view: DOM helpers, API client, formatting,
// and the polling timer. Views import from here and never touch fetch or
// innerHTML directly. All remote text is inserted as text nodes, because task
// logs and agent messages are untrusted input.

export const $ = (s) => document.querySelector(s);
export const ACTIVE = ["queued", "running", "pending_approval"];

// ---- DOM ----
// Flatten nested arrays and drop empty values, so views can write `cond ? node : null`.
const clean = (kids) => kids.flat(Infinity).filter((k) => k != null && k !== false);

export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && k !== "list") el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...clean(kids));
  return el;
}
export const fill = (el, ...kids) => el.replaceChildren(...clean(kids));
// Each item becomes its own flex child, so the gap separates them.
export const meta = (...items) => h("div", { class: "meta" }, clean(items).map((i) => h("span", {}, i)));
export const pill = (status) => h("span", { class: "pill " + status }, String(status).replaceAll("_", " "));
// Agents end a conversation with this marker; people do not need to see it.
export const spoken = (text) => String(text).replace(/\s*\[\[DONE\]\]\s*$/, "");
// Each agent keeps one colour and two letters everywhere, so it is recognised before its name is read.
const AGENT_MARK = { claude: "Cl", codex: "Cx", antigravity: "Ag" };
export const agentMark = (name) => AGENT_MARK[name] || String(name).slice(0, 2);
export const agentClass = (name) => "a-" + (AGENT_MARK[name] ? name : "other");
export const avatar = (name) => h("span", { class: "avatar " + agentClass(name), "aria-hidden": "true" }, agentMark(name));
export const option = (value, label = value) => h("option", { value }, label);

// ---- per-browser preferences (token, last choices, drafts) ----
export const prefs = {
  get(k, d = "") { try { return localStorage.getItem("fleet." + k) ?? d; } catch { return d; } },
  set(k, v) { try { v == null ? localStorage.removeItem("fleet." + k) : localStorage.setItem("fleet." + k, v); } catch {} },
};

// ---- API ----
export class ApiError extends Error { constructor(status, msg) { super(msg); this.status = status; } }
export const session = { me: null, onSignedOut: () => {} };

// A readable reason for a failed request: the server's text, a 422 field list, or the status.
export function errorText(status, detail) {
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail) && detail.length) {
    return detail.map((d) => {
      const field = (d?.loc || []).filter((x) => x !== "body" && x !== "query").join(".");
      return (field ? field + ": " : "") + (d?.msg || "invalid value");
    }).join("; ");
  }
  return `Request failed (${status})`;
}

// After a few requests in a row cannot reach the node, say so; the next answer clears it.
const link = { failures: 0 };
function connection(ok) {
  link.failures = ok ? 0 : link.failures + 1;
  const b = $("#offline");
  if (!b) return;
  const down = link.failures >= 2;
  if (down === !b.hidden) return;
  b.textContent = down ? "Connection lost, retrying…" : "";
  b.hidden = !down;
}

export async function api(path, { method = "GET", body, params } = {}) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v != null && v !== "") qs.append(k, v);
  let r;
  try {
    r = await fetch("/api/v1" + path + (qs.size ? "?" + qs : ""), {
      method,
      headers: { Authorization: "Bearer " + prefs.get("token"), ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    connection(false);
    throw new ApiError(0, "Could not reach this node. Check the connection and try again.");
  }
  connection(true);
  if (r.status === 401) { prefs.set("token", null); session.me = null; session.onSignedOut(); throw new ApiError(401, "Signed out"); }
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new ApiError(r.status, errorText(r.status, data?.detail));
  return data ?? {};
}
export const can = (scope) => !!session.me?.scopes.includes(scope);

// The live region stays in the page; clearing it first makes a repeated message be announced again.
export function toast(msg) {
  const t = $("#toast");
  clearTimeout(toast.timer);
  t.textContent = ""; t.classList.remove("show");
  toast.timer = setTimeout(() => {
    t.textContent = msg; t.classList.add("show");
    toast.timer = setTimeout(() => { t.classList.remove("show"); t.textContent = ""; }, 3500);
  }, 50);
}
// Wrap an event handler so a failed request shows its reason instead of failing silently.
export const guard = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { if (e.status !== 401) toast(e.message); } };

// True while a "tap again to confirm" button is waiting inside el: redrawing it would disarm it.
export const hasArmed = (el) => !!el?.querySelector("button.armed");

// Destructive buttons ask for a second tap within 4 seconds instead of a dialog.
export function confirmButton(label, cls, action) {
  let armed = null;
  const b = h("button", { class: cls, type: "button" }, label);
  const disarm = () => { clearTimeout(armed); armed = null; b.textContent = label; b.classList.remove("armed"); };
  b.onclick = guard(async () => {
    if (!armed) { b.textContent = "Tap again to confirm"; b.classList.add("armed"); armed = setTimeout(disarm, 4000); return; }
    disarm();
    await action();
  });
  return b;
}

// Desktop habit: Ctrl+Enter (or Cmd+Enter) in a text box submits its form.
export function submitOnCtrlEnter(textarea) {
  textarea.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); textarea.form?.requestSubmit(); }
  });
  return textarea;
}

// ---- formatting ----
export const ago = (ts) => {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + "m ago";
  if (s < 86400) return Math.floor(s / 3600) + "h ago";
  return new Date(ts * 1000).toLocaleDateString();
};
export const seconds = (s) => (s < 60 ? Math.round(s) + "s" : s < 3600 ? Math.floor(s / 60) + "m " + Math.round(s % 60) + "s" : (s / 3600).toFixed(1) + "h");
// What a task's run cost, for any harness; tasks stored before cost_usd existed kept it in meta.
export const cost = (t) => t.cost_usd ?? t.meta?.total_cost_usd ?? null;
export const dur = (t) => (t.started_at ? seconds((t.finished_at || Date.now() / 1000) - t.started_at) : null);
export const taskHref = (t) => `#/tasks/${t.id}/${encodeURIComponent(t.node)}`;

// Link to a node's PC Remote page. The URL comes from a peer, so only http(s) is allowed
// (a "javascript:" URL would run in this page and could read the stored token).
export function remoteHref(n) {
  if (!n.remote?.length) return null;
  if (n.self) return "/remote/";
  let u;
  try { u = new URL(n.url); } catch { return null; }
  if (u.protocol !== "http:" && u.protocol !== "https:") return null;
  return u.origin + u.pathname.replace(/\/+$/, "") + "/remote/";
}

// A random UUID v4 that also works over plain http, where crypto.randomUUID is missing.
export function uuid() {
  if (globalThis.crypto?.randomUUID) { try { return crypto.randomUUID(); } catch {} }
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
  const x = [...b].map((v) => v.toString(16).padStart(2, "0")).join("");
  return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`;
}

// ---- fleet data shared by several views ----
let nodesCache = { at: 0, list: [] };
export async function nodes(force) {
  if (force || Date.now() - nodesCache.at > 8000) nodesCache = { at: Date.now(), list: await api("/nodes") };
  return nodesCache.list;
}
export const forgetNodes = () => { nodesCache.at = 0; };
export const onlineNodes = async () => (await nodes()).filter((n) => n.online);
// Agents a person can address with free text (one-tap action tables are excluded).
export const chatAgents = (node) => (node ? node.agents.filter((a) => a.available && !a.actions) : []);

// Where to start a conversation between agents that all run on one machine.
export const talkHref = (node) => (can("run") && chatAgents(node).length ? `#/rooms/new?node=${encodeURIComponent(node.name)}` : null);

export async function tasksAcross(node, status, limit = 50) {
  const targets = node ? [node] : (await onlineNodes()).map((n) => n.name);
  const lists = await Promise.all(targets.map((n) =>
    api("/tasks", { params: { node: n, limit, ...(status ? { status } : {}) } }).catch(() => [])));
  return lists.flat().sort((a, b) => b.created_at - a.created_at);
}

// ---- polling: tied to the current page, paused while the tab is hidden ----
const page = { gen: 0, timers: [], cleanups: [] };
export function newPage() {
  page.gen++; page.timers.forEach(clearTimeout); page.timers = [];
  page.cleanups.splice(0).forEach((fn) => { try { fn(); } catch {} });
  return page.gen;
}
// Run fn when the user leaves the current page (observers, listeners).
export const onLeave = (fn) => page.cleanups.push(fn);
export const isCurrent = (gen) => gen === page.gen;
export function every(ms, fn) {
  const mine = page.gen;
  const tick = async () => {
    if (mine !== page.gen) return;
    if (!document.hidden) { try { await fn(); } catch {} }
    if (mine === page.gen) page.timers.push(setTimeout(tick, ms));
  };
  page.timers.push(setTimeout(tick, ms));
}
