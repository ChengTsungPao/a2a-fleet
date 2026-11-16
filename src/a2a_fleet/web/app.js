// Shell and router. Each view lives in views/<name>.js and exports
// `async function view(render, args, query)`. To add a page: write the view,
// add it to ROUTES, and (if it needs a tab) add a link in index.html.

import { $, api, fill, h, isCurrent, newPage, nodes, prefs, session } from "./lib.js";
import { view as fleet } from "./views/fleet.js";
import { view as map } from "./views/map.js";
import { view as rooms } from "./views/rooms.js";
import { view as tasks } from "./views/tasks.js";
import { view as approvals } from "./views/approvals.js";
import { view as audit } from "./views/audit.js";
import { view as compose } from "./views/compose.js";

const ROUTES = { fleet, map, rooms, tasks, approvals, audit, new: compose };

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
      const r = await fetch("/api/v1/me", { headers: { Authorization: "Bearer " + input.value.trim() } });
      if (r.ok) { prefs.set("token", input.value.trim()); session.me = await r.json(); route(); }
      else err.textContent = "That token was not accepted.";
    },
  }, h("h1", {}, "Sign in"),
    h("p", { class: "muted small" }, "Paste an access token for this node. Create one with ", h("code", {}, "fleet token new"), "."),
    h("label", { htmlFor: "token" }, "Access token"), input, err,
    h("div", { class: "actions" }, h("button", { class: "primary" }, "Sign in")));
}

async function route() {
  const gen = newPage();
  const view = $("#view");
  const [path, query] = (location.hash.slice(2) || "fleet").split("?");
  const [name, ...args] = path.split("/").map(decodeURIComponent);
  const signedIn = !!prefs.get("token");
  document.querySelectorAll(".tabs a").forEach((a) =>
    a.dataset.tab === name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  $(".tabs").hidden = $(".fab").hidden = !signedIn;
  if (!signedIn) return fill(view, loginView());

  // The floating button starts whatever the current section is about.
  const inRooms = name === "rooms";
  $(".fab").hidden = name === "new" || (inRooms && args.length > 0);
  $(".fab").href = inRooms ? "#/rooms/new" : "#/new";
  $(".fab span").textContent = inRooms ? "New conversation" : "New task";

  try {
    if (!session.me) session.me = await api("/me");
    fill($("#whoami"), `${session.me.name} · ${session.me.role}`, h("button", { class: "link", onclick: signOut }, "Sign out"));
    const render = (...kids) => { if (isCurrent(gen)) fill(view, kids); };
    await (ROUTES[name] || fleet)(render, args, new URLSearchParams(query || ""));
  } catch (e) {
    if (isCurrent(gen) && e.status !== 401) fill(view, h("div", { class: "banner bad" }, e.message));
  }
  refreshBadge();
}

session.onSignedOut = route;
window.addEventListener("hashchange", route);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshBadge(); });
route();
