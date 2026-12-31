// Shell and router. Each view lives in views/<name>.js and exports
// `async function view(render, args, query)`. To add a page: write the view,
// add it to ROUTES, and (if it needs a tab) add a link in index.html.

import { $, api, fill, h, isCurrent, newPage, nodes, prefs, session } from "./lib.js";
import { view as fleet } from "./views/fleet.js";
import { view as map } from "./views/map.js";
import { view as rooms } from "./views/rooms.js";
import { view as tasks } from "./views/tasks.js";
import { view as work } from "./views/work.js";
import { view as audit } from "./views/audit.js";
import { view as compose } from "./views/compose.js";
import { view as settings } from "./views/settings.js";

const ROUTES = { work, fleet, map, settings, rooms, tasks, audit, new: compose };
// Old links (bookmarks, home-screen tiles) to pages that are now part of Work. Single tasks and
// conversations keep their own pages, so only the bare lists of those two move.
const movedToWork = (name, args) =>
  name === "approvals" || name === "sessions" || ((name === "tasks" || name === "rooms") && !args.length);
// The tab a page belongs to: everything about tasks, sessions and conversations is Work.
const tabOf = (name) => (["fleet", "map", "settings", "audit"].includes(name) ? name : "work");

async function refreshBadge() {
  if (!prefs.get("token")) return;
  try {
    const n = (await nodes()).reduce((s, x) => s + (x.pending_approval || 0), 0);
    $("#badge").textContent = n; $("#badge").hidden = !n;
  } catch {}
}

function signOut() { prefs.set("token", null); session.me = null; route(); }

function loginView() {
  const input = h("input", { id: "token", type: "password", placeholder: "flt_…", autocomplete: "current-password", required: true });
  const err = h("p", { class: "small", style: "color:var(--no)" });
  return h("form", {
    class: "card", style: "max-width:420px;margin:12vh auto 0",
    onsubmit: async (e) => {
      e.preventDefault();
      let r;
      try { r = await fetch("/api/v1/me", { headers: { Authorization: "Bearer " + input.value.trim() } }); }
      catch { err.textContent = "Could not reach this node. Check the connection and try again."; return; }
      if (r.ok) { prefs.set("token", input.value.trim()); session.me = await r.json(); route(); }
      else err.textContent = "That token was not accepted.";
    },
  }, h("h1", {}, "Sign in"),
    h("p", { class: "muted small" }, "Paste an access token for this node. Create one with ", h("code", {}, "fleet token new"), "."),
    h("label", { htmlFor: "token" }, "Access token"), input, err,
    h("div", { class: "actions" }, h("button", { class: "primary" }, "Sign in")));
}

// The name of a page, for the window title.
function pageTitle(name, args, signedIn) {
  if (!signedIn) return "Sign in";
  if (name === "rooms" && args.length) return args[0] === "new" ? "New conversation" : "Conversation";
  if (name === "tasks" && args.length) return "Task";
  if (name === "work" && args.length) return "Thread";
  return { work: "Work", fleet: "Fleet", map: "Map", settings: "Settings", audit: "Audit log", new: "New task" }[name] || "";
}

// After a route change, move focus to the new page's heading (or the page) so keyboard and
// screen-reader users start there, unless the page already focused one of its own fields.
function focusPage(view) {
  if (view.contains(document.activeElement)) return;
  const target = view.querySelector("h1") || view;
  if (target !== view) target.tabIndex = -1;
  target.focus({ preventScroll: true });
}

async function route() {
  const gen = newPage();
  const view = $("#view");
  const [path, query] = (location.hash.slice(2) || "work").split("?");
  const [name, ...args] = path.split("/").map(decodeURIComponent);
  if (movedToWork(name, args)) { location.replace("#/work"); return; }
  const signedIn = !!prefs.get("token");
  document.querySelectorAll(".tabs a").forEach((a) =>
    a.dataset.tab === tabOf(name) ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  $(".tabs").hidden = $(".fab").hidden = !signedIn;
  const title = pageTitle(name, args, signedIn);
  document.title = title ? `${title} · Fleet` : "Fleet";
  if (!signedIn) { fill(view, loginView()); return focusPage(view); }

  // "New task", except where the page has its own box at the bottom (a chat, a thread) or is a form
  $(".fab").hidden = name === "new" || name === "settings" || ((name === "rooms" || name === "work") && args.length > 0);

  // Only a page that takes a moment shows placeholders, so quick ones do not flash.
  const loading = setTimeout(() => {
    if (!isCurrent(gen)) return;
    view.setAttribute("aria-busy", "true");
    fill(view, h("h1", {}, title || "Loading…"), [1, 2, 3].map(() => h("div", { class: "skeleton" })));
  }, 250);
  try {
    if (!session.me) session.me = await api("/me");
    const me = session.me;
    fill($("#whoami"), me.name === me.role ? me.name : `${me.name} · ${me.role}`, h("a", { href: "#/audit", class: "small" }, "Audit"),
      h("button", { class: "link", onclick: signOut }, "Sign out"));
    const render = (...kids) => { clearTimeout(loading); if (isCurrent(gen)) { view.removeAttribute("aria-busy"); fill(view, kids); } };
    await (ROUTES[name] || work)(render, args, new URLSearchParams(query || ""));
  } catch (e) {
    clearTimeout(loading);
    if (isCurrent(gen)) view.removeAttribute("aria-busy");
    if (isCurrent(gen) && e.status !== 401) fill(view, h("div", { class: "banner bad" }, e.message));
  }
  if (isCurrent(gen)) focusPage(view);
  refreshBadge();
}

session.onSignedOut = route;
window.addEventListener("hashchange", route);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshBadge(); });
route();
